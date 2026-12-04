import asyncio
import json
import subprocess
from types import SimpleNamespace as NS

import httpx
import pytest

from conftest import LocalEnvironment,agent,context
from test_agent import response,transport,load_trace
from custom_agent.react_bash_agent import SUBMIT_COMMAND


def test_cancellation_during_inference_preserves_source_trajectory_and_usage(repo,tmp_path,monkeypatch):
    async def scenario():
        reached=asyncio.Event();count=0
        async def handler(request):
            nonlocal count;count+=1
            if count==1:return httpx.Response(200,json=response('python3 -c "from pathlib import Path; p=Path(\'value.py\'); p.write_text(p.read_text().replace(\'old\',\'fixed\'))"'))
            reached.set();await asyncio.Event().wait()
        transport(monkeypatch,handler);a=agent(tmp_path/'logs');ctx=context()
        task=asyncio.create_task(a.run('fixture',LocalEnvironment(repo),ctx))
        await asyncio.wait_for(reached.wait(),5);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        trace=load_trace(a)
        assert trace['stop_reason']=='cancelled' and trace['finished_at']
        assert ctx.n_input_tokens==100 and ctx.n_output_tokens==20 and ctx.n_cache_tokens==7
        assert ctx.metadata['stop_reason']=='cancelled'
        assert 'fixed' in (repo/'value.py').read_text()
        assert subprocess.check_output(['git','diff'],cwd=repo,text=True)
        assert not list(a.logs_dir.rglob('*.tmp'))
    asyncio.run(scenario())


def test_cancellation_during_command_records_unknown_result_without_fake_success(repo,tmp_path,monkeypatch):
    async def scenario():
        reached=asyncio.Event()
        class BlockingEnvironment:
            async def exec(self,*args,**kw):
                if kw.get('timeout_sec')!=180:return NS(return_code=1,stdout='',stderr='helper unavailable')
                reached.set();await asyncio.Event().wait()
        async def handler(request):return httpx.Response(200,json=response('long_fixture_command'))
        transport(monkeypatch,handler);a=agent(tmp_path/'logs');ctx=context()
        task=asyncio.create_task(a.run('fixture',BlockingEnvironment(),ctx))
        await asyncio.wait_for(reached.wait(),5);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        trace=load_trace(a);record=json.loads((a.logs_dir/trace['steps'][0]['command_results'][0]).read_text())
        assert trace['stop_reason']=='cancelled' and record['error']=='cancelled'
        assert record['return_code'] is None and record['stdout'] is None
        assert ctx.n_input_tokens==100 and ctx.n_output_tokens==20
    asyncio.run(scenario())


def test_twenty_parallel_trials_have_separate_connections_usage_and_logs(tmp_path,monkeypatch):
    async def scenario():
        arrived=0;peak=0;active=0;ready=asyncio.Event();counts={}
        async def handler(request):
            nonlocal arrived,active,peak
            body=json.loads(request.content);issue=body['messages'][1]['content'];counts[issue]=counts.get(issue,0)+1
            if counts[issue]==1:
                arrived+=1;active+=1;peak=max(peak,active)
                if arrived==20:ready.set()
                await ready.wait();active-=1
                return httpx.Response(200,json=response('printf '+issue))
            return httpx.Response(200,json=response(SUBMIT_COMMAND))
        class Environment:
            def __init__(self,label):self.label=label
            async def exec(self,command,**kwargs):return NS(return_code=0,stdout=self.label,stderr='')
        transport(monkeypatch,handler)
        agents=[agent(tmp_path/str(i)) for i in range(20)];contexts=[context() for _ in agents]
        await asyncio.wait_for(asyncio.gather(*(a.run('TRIAL-'+str(i),Environment('TRIAL-'+str(i)),contexts[i]) for i,a in enumerate(agents))),10)
        assert peak==20 and len(counts)==20
        for i,a in enumerate(agents):
            trace=load_trace(a)
            assert trace['stop_reason']=='submitted' and contexts[i].n_input_tokens==300
            assert trace['messages'][1]['content']=='TRIAL-'+str(i)
            records=list((a.logs_dir/'command-results').glob('*.json'))
            assert len(records)==2
            assert all(json.loads(p.read_text())['stdout']=='TRIAL-'+str(i) for p in records)
    asyncio.run(scenario())


def test_failed_trial_does_not_abort_healthy_neighbor(tmp_path,monkeypatch):
    async def scenario():
        async def handler(request):
            body=json.loads(request.content)
            if body['messages'][1]['content']=='bad':return httpx.Response(401,json={'error':'fixture'})
            return httpx.Response(200,json=response(SUBMIT_COMMAND))
        class Environment:
            async def exec(self,*a,**kw):return NS(return_code=0,stdout='',stderr='')
        transport(monkeypatch,handler);bad=agent(tmp_path/'bad');good=agent(tmp_path/'good')
        results=await asyncio.gather(bad.run('bad',Environment(),context()),good.run('good',Environment(),context()),return_exceptions=True)
        assert isinstance(results[0],RuntimeError) and results[1] is None
        assert load_trace(bad)['stop_reason']=='error' and load_trace(good)['stop_reason']=='submitted'
    asyncio.run(scenario())
