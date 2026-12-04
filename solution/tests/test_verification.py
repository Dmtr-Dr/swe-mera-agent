import asyncio
import hashlib
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace as NS

import httpx
import pytest

from conftest import LocalEnvironment, agent, context
from test_agent import response, transport, load_trace
from custom_agent.react_bash_agent import SUBMIT_COMMAND
from custom_agent.final_verification import FinalVerification, bounded


def test_exactly_one_checkpoint_allows_edit_check_and_second_submit(repo,tmp_path,monkeypatch):
    actions=iter([SUBMIT_COMMAND,
        'python3 -c "from pathlib import Path; p=Path(\'value.py\'); p.write_text(p.read_text().replace(\'old\',\'fixed\'))"',
        'python3 -c "import value; assert value.value()==\'fixed\'"',SUBMIT_COMMAND])
    payloads=[]
    async def handler(request):
        payloads.append(json.loads(request.content))
        if len(payloads)==2:
            checkpoint=payloads[-1]['messages'][-1]['content']
            assert 'Submission deferred once' in checkpoint and 'original issue scenario' in checkpoint
            assert 'boundary case' in checkpoint and 'Missing dependencies' in checkpoint
        return httpx.Response(200,json=response(next(actions)))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs');env=LocalEnvironment(repo)
    asyncio.run(a.run('return fixed',env,context()))
    trace=load_trace(a)
    assert trace['stop_reason']=='submitted' and len(trace['steps'])==4
    assert trace['final_verification']['checkpoint_count']==1
    assert [c for c,_ in env.calls].count(SUBMIT_COMMAND)==1
    assert 'fixed' in (repo/'value.py').read_text()
    assert sum('Submission deferred once' in m['content'] for m in trace['messages'] if m['role']=='tool')==1


def test_snapshot_is_read_only_relative_to_start_and_lists_new_files(repo,tmp_path):
    async def scenario():
        env=LocalEnvironment(repo);verify=FinalVerification(env,tmp_path/'logs','/testbed')
        await verify.start(); start=verify.base_commit
        (repo/'value.py').write_text('def value():\n    return "fixed"\n')
        # A task-side commit must not redefine the checkpoint baseline.
        subprocess.run(['git','-c','user.email=fixture@example.test','-c','user.name=Fixture','commit','-am','candidate','-q'],cwd=repo,check=True)
        (repo/'new file.py').write_text('VALUE = 1\n')
        index=repo/'.git/index';index_before=index.read_bytes()
        files_before={p.name:p.read_bytes() for p in repo.iterdir() if p.is_file()}
        shown=await verify.checkpoint()
        assert verify.base_commit==start and '-    return "old"' in shown and '+    return "fixed"' in shown
        assert 'New file names' in shown and 'new file.py' in shown
        assert index.read_bytes()==index_before
        assert files_before=={p.name:p.read_bytes() for p in repo.iterdir() if p.is_file()}
        saved=json.loads((verify.logs_dir/'final-verification.json').read_text())
        assert saved['base_commit']==start
        assert any('new file.py' in name for name in saved['new_files'])
        assert all(options.get('env')=={'GIT_OPTIONAL_LOCKS':'0'} for _,options in env.helper_calls[1:])
        assert not any('git add' in c or 'git reset' in c for c,_ in env.helper_calls)
    asyncio.run(scenario())


def test_failed_snapshot_does_not_prevent_second_submit(repo,tmp_path,monkeypatch):
    class BrokenSnapshot(LocalEnvironment):
        async def exec(self,command,**kwargs):
            if kwargs.get('timeout_sec')==15:raise OSError('fixture snapshot unavailable')
            return await super().exec(command,**kwargs)
    payloads=[]
    async def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200,json=response(SUBMIT_COMMAND))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs')
    asyncio.run(a.run('fixture',BrokenSnapshot(repo),context()))
    assert len(payloads)==2
    assert load_trace(a)['stop_reason']=='submitted'
    assert 'snapshot_error' in payloads[-1]['messages'][-1]['content']


def test_missing_base_commit_is_explicit_and_does_not_invent_a_diff(repo,tmp_path):
    class NoCommit(LocalEnvironment):
        async def exec(self,command,**kwargs):
            if command=='git rev-parse --verify HEAD':return NS(return_code=128,stdout='',stderr='no HEAD')
            return await super().exec(command,**kwargs)
    async def scenario():
        verify=FinalVerification(NoCommit(repo),tmp_path/'logs','/testbed')
        await verify.start();shown=await verify.checkpoint()
        assert 'partial_base_unavailable' in shown
        assert [r['name'] for r in verify.state['records']]==['status_including_new_files']
    asyncio.run(scenario())


def test_last_allowed_step_submits_immediately_and_records_skip(repo,tmp_path,monkeypatch):
    calls=0
    async def handler(request):
        nonlocal calls;calls+=1
        return httpx.Response(200,json=response(SUBMIT_COMMAND))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs',max_steps=1);env=LocalEnvironment(repo)
    asyncio.run(a.run('fixture',env,context()))
    trace=load_trace(a)
    assert calls==1 and trace['stop_reason']=='submitted'
    assert trace['final_verification']['status']=='skipped_last_step'
    assert trace['final_verification']['checkpoint_count']==0
    assert [c for c,_ in env.calls]==[SUBMIT_COMMAND]


def test_combined_echo_is_not_the_official_standalone_submit(repo,tmp_path,monkeypatch):
    actions=iter(['printf before; '+SUBMIT_COMMAND,SUBMIT_COMMAND,SUBMIT_COMMAND])
    async def handler(request):return httpx.Response(200,json=response(next(actions)))
    transport(monkeypatch,handler);a=agent(tmp_path/'logs')
    asyncio.run(a.run('fixture',LocalEnvironment(repo),context()))
    trace=load_trace(a)
    assert len(trace['steps'])==3 and trace['final_verification']['checkpoint_count']==1
    assert len(trace['steps'][0]['command_results'])==1 and not trace['steps'][1]['command_results']


def test_display_truncation_is_marked_and_full_snapshot_saved(repo,tmp_path):
    async def scenario():
        verify=FinalVerification(LocalEnvironment(repo),tmp_path/'logs','/testbed')
        await verify.start();(repo/'value.py').write_text('x'*50000+'\n')
        shown=await verify.checkpoint()
        full=next(r['stdout'] for r in verify.state['records'] if r['name']=='diff')
        assert len(full)>24000 and 'snapshot truncated' in shown
        assert len(bounded(full,24000))==24000
        assert len(json.loads((verify.logs_dir/'final-verification.json').read_text())['records'][0]['stdout'])>24000
    asyncio.run(scenario())


def test_cancellation_during_checkpoint_preserves_usage_and_candidate(repo,tmp_path,monkeypatch):
    async def scenario():
        reached=asyncio.Event()
        class SlowSnapshot(LocalEnvironment):
            async def exec(self,command,**kwargs):
                if kwargs.get('timeout_sec')==15:
                    reached.set();await asyncio.Event().wait()
                return await super().exec(command,**kwargs)
        actions=iter(['printf changed > new.py',SUBMIT_COMMAND])
        async def handler(request):return httpx.Response(200,json=response(next(actions)))
        transport(monkeypatch,handler);a=agent(tmp_path/'logs');ctx=context()
        task=asyncio.create_task(a.run('fixture',SlowSnapshot(repo),ctx))
        await asyncio.wait_for(reached.wait(),5);task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert load_trace(a)['stop_reason']=='cancelled' and ctx.n_input_tokens==200
        assert (repo/'new.py').read_text()=='changed'
        assert (a.logs_dir/'final-verification.json').exists()
    asyncio.run(scenario())


def test_one_overall_snapshot_timeout_not_three_independent_deadlines(repo,tmp_path,monkeypatch):
    import custom_agent.final_verification as module
    real_timeout=asyncio.timeout;limits=[]
    def fast_timeout(seconds):
        limits.append(seconds)
        return real_timeout(0.02 if seconds==15 else seconds)
    async def scenario():
        class Slow(LocalEnvironment):
            async def exec(self,command,**kwargs):
                if kwargs.get('timeout_sec')==15:await asyncio.Event().wait()
                return await super().exec(command,**kwargs)
        verify=FinalVerification(Slow(repo),tmp_path/'logs','/testbed')
        await verify.start();shown=await verify.checkpoint()
        assert 'snapshot_error' in shown and verify.state['error']=='TimeoutError'
        assert limits.count(15)==1
    monkeypatch.setattr(module.asyncio,'timeout',fast_timeout)
    asyncio.run(scenario())
