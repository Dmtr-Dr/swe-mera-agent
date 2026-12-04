import asyncio
import copy
import json
from types import SimpleNamespace as NS

import httpx
import pytest

from conftest import LocalEnvironment,ROOT,agent,context
import custom_agent.react_bash_agent as module
from custom_agent.react_bash_agent import BASH_TOOL,SAMPLING,SUBMIT_COMMAND,SYSTEM_PROMPT


def response(command=None,*,name='bash',arguments=None,finish='tool_calls',text=None,reasoning=None):
    calls=[] if command is None and arguments is None else [{'id':'fixture-call','type':'function',
        'function':{'name':name,'arguments':json.dumps({'command':command}) if arguments is None else arguments}}]
    message={'role':'assistant','content':text,'tool_calls':calls}
    if reasoning:message['reasoning_content']=reasoning
    return {'id':'fixture','object':'chat.completion','model':'qwen38-27b-chat',
        'choices':[{'index':0,'finish_reason':finish,'message':message}],
        'usage':{'prompt_tokens':100,'completion_tokens':20,'prompt_tokens_details':{'cached_tokens':7}}}


def transport(monkeypatch,handler):
    real=httpx.AsyncClient
    def client(**kwargs):
        assert kwargs['timeout'].read==600 and kwargs['timeout'].connect==30
        return real(**kwargs,transport=httpx.MockTransport(handler))
    monkeypatch.setattr(module.httpx,'AsyncClient',client)


def load_trace(agent):return json.loads((agent.logs_dir/'react-bash-trajectory.json').read_text())


def test_full_native_http_read_baseline_edit_check_diff_submit(repo,tmp_path,monkeypatch):
    actions=iter(['cat value.py',
        'python3 -c "import value; assert value.value()==\'fixed\'"',
        'python3 -c "from pathlib import Path; p=Path(\'value.py\'); p.write_text(p.read_text().replace(\'old\',\'fixed\'))"',
        'python3 -c "import value; assert value.value()==\'fixed\'"',
        'git diff -- value.py',SUBMIT_COMMAND,SUBMIT_COMMAND])
    payloads=[]
    async def handler(request):
        assert str(request.url)=='http://inference.invalid/v1/chat/completions'
        assert request.headers['authorization']=='Bearer private-fixture-key'
        body=json.loads(request.content);payloads.append(body)
        thinks='chat_template_kwargs' in body
        assert body['model']=='qwen38-27b-chat' and body['max_tokens']==(16384 if thinks else 8192)
        assert body['tools']==[BASH_TOOL] and body['tool_choice']=='auto'
        assert all(body[k]==v for k,v in SAMPLING.items()) or (thinks and
            body['chat_template_kwargs']=={'enable_thinking':True,'preserve_thinking':True} and body['top_p']==0.95)
        assert not {'reasoning_effort','enable_thinking'} & body.keys()
        return httpx.Response(200,json=response(next(actions)))
    transport(monkeypatch,handler)
    a=agent(tmp_path/'logs');ctx=context();env=LocalEnvironment(repo)
    asyncio.run(a.run('Repair value() to return fixed',env,ctx))
    trace=load_trace(a)
    assert trace['stop_reason']=='submitted' and len(payloads)==7
    assert ctx.metadata['stop_reason']=='submitted' and 'accepted' not in ctx.metadata
    assert ctx.n_input_tokens==700 and ctx.n_output_tokens==140 and ctx.n_cache_tokens==49
    assert 'return "fixed"' in (repo/'value.py').read_text()
    logs=[json.loads(p.read_text()) for p in sorted((a.logs_dir/'command-results').glob('*.json'))]
    assert len(logs)==6 and logs[1]['return_code']!=0 and logs[3]['return_code']==0
    assert '-    return "old"' in logs[4]['stdout'] and '+    return "fixed"' in logs[4]['stdout']
    assert all(options=={'cwd':'/testbed','timeout_sec':180} for _,options in env.calls)
    assert 'private-fixture-key' not in '\n'.join(p.read_text() for p in a.logs_dir.rglob('*') if p.is_file())
    assert sorted(p.name for p in repo.iterdir() if p.is_file())==['value.py']


@pytest.mark.parametrize('bad',[
    response('touch MUST_NOT_EXECUTE',name='unknown'),
    response(arguments='{"command":"touch MUST_NOT_EXECUTE',finish='length'),
    response(arguments='[]'),response(arguments='{"command":null}'),
    response(text='touch MUST_NOT_EXECUTE',reasoning='bash touch MUST_NOT_EXECUTE',finish='stop'),
])
def test_invalid_or_incomplete_actions_recover_without_executing_text(repo,tmp_path,monkeypatch,bad):
    replies=iter([bad,response('printf harmless'),response(SUBMIT_COMMAND),response(SUBMIT_COMMAND)])
    async def handler(request):return httpx.Response(200,json=next(replies))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs');env=LocalEnvironment(repo)
    asyncio.run(a.run('fixture',env,context()))
    assert not (repo/'MUST_NOT_EXECUTE').exists()
    assert [c for c,_ in env.calls]==['printf harmless',SUBMIT_COMMAND]
    assert load_trace(a)['stop_reason']=='submitted'


def test_command_error_and_duplicate_are_evidence_not_task_failure(repo,tmp_path,monkeypatch):
    replies=iter([response('false'),response('false'),response('printf next'),response(SUBMIT_COMMAND),response(SUBMIT_COMMAND)])
    async def handler(request):return httpx.Response(200,json=next(replies))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs');env=LocalEnvironment(repo)
    asyncio.run(a.run('fixture',env,context()))
    assert [c for c,_ in env.calls]==['false','printf next',SUBMIT_COMMAND]
    trace=load_trace(a)
    assert trace['stop_reason']=='submitted' and 'exit_code: 1' in trace['steps'][0]['tool_results'][0]['content']
    assert 'skipped' in trace['steps'][1]['tool_results'][0]['content']


def test_full_output_is_saved_before_display_truncation(repo,tmp_path,monkeypatch):
    replies=iter([response('python3 -c "print(\'START\'+\'x\'*25000+\'END\')"'),response(SUBMIT_COMMAND),response(SUBMIT_COMMAND)])
    async def handler(request):return httpx.Response(200,json=next(replies))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs')
    asyncio.run(a.run('fixture',LocalEnvironment(repo),context()))
    trace=load_trace(a);shown=trace['steps'][0]['tool_results'][0]['content']
    full=json.loads((a.logs_dir/trace['steps'][0]['command_results'][0]).read_text())
    assert full['stdout']=='START'+'x'*25000+'END\n'
    assert 'characters omitted' in shown and len(shown)<12100


def history(n=20):
    messages=[{'role':'system','content':SYSTEM_PROMPT},{'role':'user','content':'FULL ORIGINAL ISSUE'}]
    for i in range(n):
        arguments=json.dumps({'command':'printf '+str(i)+'x'*5000})
        messages.extend([{'role':'assistant','content':'thought','tool_calls':[{'id':str(i),'type':'function',
            'function':{'name':'bash','arguments':arguments}}]},
            {'role':'tool','tool_call_id':str(i),'name':'bash','content':'output-'+str(i)+'x'*12000}])
    return messages


def test_history_keeps_whole_pairs_and_unmodified_long_command_arguments(tmp_path):
    a=agent(tmp_path,max_history_steps=12);a._compact_history=True;messages=history();before=copy.deepcopy(messages)
    bounded=a._request_messages(messages)
    assert len([m for m in bounded if m['role']=='assistant'])==12
    assert bounded[1]['content']=='FULL ORIGINAL ISSUE' and 'omitted' in bounded[0]['content']
    for index in range(2,len(bounded),2):
        assistant,tool=bounded[index:index+2]
        assert assistant['role']=='assistant' and tool['role']=='tool'
        call=assistant['tool_calls'][0]
        assert call['id']==tool['tool_call_id']
        original=next(m for m in before if m.get('tool_calls',[{}])[0].get('id')==call['id'])
        assert call['function']['arguments']==original['tool_calls'][0]['function']['arguments']
        assert len(json.loads(call['function']['arguments'])['command'])>4000
    tools=[m for m in bounded if m['role']=='tool']
    assert all('characters omitted' in m['content'] for m in tools[:-6])
    assert all('characters omitted' not in m['content'] for m in tools[-6:])
    assert messages==before


def test_context_overflow_compacts_then_shrinks_history_and_recovers_within_four_attempts(tmp_path):
    a=agent(tmp_path,max_history_steps=12);sizes=[]
    async def scenario():
        async def handler(request):
            body=json.loads(request.content);sizes.append(sum(m['role']=='assistant' for m in body['messages']))
            if len(sizes)<4:return httpx.Response(400,json={'error':'maximum context length exceeded'})
            return httpx.Response(200,json=response(SUBMIT_COMMAND))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result=await a._chat_completion(client,'http://inference.invalid/v1/chat/completions','key',history())
            assert result['choices'][0]['message']['tool_calls']
    asyncio.run(scenario());assert sizes==[12,12,6,3]
    assert a._compact_history and a._history_cap==3


@pytest.mark.parametrize('code',[408,409,429,500,503,'timeout'])
def test_temporary_api_failure_recovers_and_preserves_backoff(tmp_path,monkeypatch,code):
    a=agent(tmp_path);attempts=0;pauses=[]
    async def fast_sleep(seconds):pauses.append(seconds)
    monkeypatch.setattr(module.asyncio,'sleep',fast_sleep)
    async def scenario():
        async def handler(request):
            nonlocal attempts
            attempts+=1
            if attempts<=3:
                if code=='timeout':raise httpx.ReadTimeout('fixture',request=request)
                return httpx.Response(code,json={'error':'temporary fixture'})
            return httpx.Response(200,json=response(SUBMIT_COMMAND))
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await a._chat_completion(client,'http://inference.invalid/v1/chat/completions','key',history())
    asyncio.run(scenario());assert attempts==4 and pauses==[1,2,4]


def test_fatal_api_failure_is_not_retried_and_records_error(repo,tmp_path,monkeypatch):
    count=0
    async def handler(request):
        nonlocal count;count+=1
        return httpx.Response(401,json={'error':'fixture auth failed'})
    transport(monkeypatch,handler);a=agent(tmp_path/'logs')
    with pytest.raises(RuntimeError,match='401'):asyncio.run(a.run('fixture',LocalEnvironment(repo),context()))
    assert count==1 and load_trace(a)['stop_reason']=='error'


@pytest.mark.parametrize('prefix',['REACT_AGENT','OPENAI'])
def test_runner_connection_is_used_and_other_provider_is_ignored(tmp_path,monkeypatch,prefix):
    for key in ['OPENAI_API_KEY','OPENAI_BASE_URL','REACT_AGENT_API_KEY','REACT_AGENT_BASE_URL']:
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv(prefix+'_API_KEY','runner-key');monkeypatch.setenv(prefix+'_BASE_URL','http://runner.invalid/v1')
    monkeypatch.setenv('OTHER_PROVIDER_API_KEY','wrong');monkeypatch.setenv('OTHER_PROVIDER_BASE_URL','http://wrong.invalid/v1')
    a=module.ReactBashAgent(logs_dir=tmp_path,model_name='openai/qwen38-27b-chat')
    assert a.model_connection.api_key=='runner-key' and a.model_connection.base_url=='http://runner.invalid/v1'
    assert a._api_model_name()=='qwen38-27b-chat'


def test_missing_runner_connection_does_not_fall_back_to_other_provider(repo,tmp_path,monkeypatch):
    for key in ['OPENAI_API_KEY','OPENAI_BASE_URL','REACT_AGENT_API_KEY','REACT_AGENT_BASE_URL']:
        monkeypatch.delenv(key,raising=False)
    monkeypatch.setenv('OTHER_PROVIDER_API_KEY','wrong');monkeypatch.setenv('OTHER_PROVIDER_BASE_URL','http://wrong.invalid/v1')
    a=module.ReactBashAgent(logs_dir=tmp_path/'logs',model_name='openai/qwen38-27b-chat')
    with pytest.raises(ValueError,match='endpoint'):asyncio.run(a.run('fixture',LocalEnvironment(repo),context()))

def test_exhausted_api_retries_stop_at_four_and_preserve_error_trajectory(repo,tmp_path,monkeypatch):
    attempts=0;pauses=[]
    async def fast_sleep(seconds):pauses.append(seconds)
    monkeypatch.setattr(module.asyncio,'sleep',fast_sleep)
    async def handler(request):
        nonlocal attempts;attempts+=1
        return httpx.Response(503,json={'error':'fixture unavailable'})
    transport(monkeypatch,handler);a=agent(tmp_path/'logs');ctx=context();env=LocalEnvironment(repo)
    with pytest.raises(RuntimeError,match='after 4 attempts'):asyncio.run(a.run('fixture',env,ctx))
    assert attempts==4 and pauses==[1,2,4] and not env.calls
    assert load_trace(a)['stop_reason']=='error' and ctx.metadata['stop_reason']=='error'


def test_command_sdk_error_is_logged_without_fabricating_exit_code(repo,tmp_path,monkeypatch):
    class Environment:
        async def exec(self,command,**kwargs):
            if command=='fixture_command':raise RuntimeError('fixture execution timed out')
            return NS(return_code=0,stdout='',stderr='')
    replies=iter([response('fixture_command'),response(SUBMIT_COMMAND),response(SUBMIT_COMMAND)])
    async def handler(request):return httpx.Response(200,json=next(replies))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs')
    asyncio.run(a.run('fixture',Environment(),context()))
    trace=load_trace(a);record=json.loads((a.logs_dir/trace['steps'][0]['command_results'][0]).read_text())
    assert record['return_code'] is None and record['stdout'] is None
    assert 'timed out' in record['error'] and trace['stop_reason']=='submitted'
    assert 'Tool execution error' in trace['steps'][0]['tool_results'][0]['content']


def test_official_step_limit_records_max_steps_without_acceptance(repo,tmp_path,monkeypatch):
    async def handler(request):return httpx.Response(200,json=response(text='No tool call',finish='stop'))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs',max_steps=2);ctx=context();env=LocalEnvironment(repo)
    asyncio.run(a.run('fixture',env,ctx))
    assert load_trace(a)['stop_reason']=='max_steps' and len(load_trace(a)['steps'])==2
    assert ctx.n_input_tokens==200 and not env.calls
