import asyncio
import os
from pathlib import Path
import signal
import subprocess
import sys
from types import SimpleNamespace as NS

import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'example_stage2'))
sys.path.insert(0,str(ROOT/'tools'))
os.environ['LITELLM_LOCAL_MODEL_COST_MAP']='True'
from custom_agent.react_bash_agent import ReactBashAgent


class LocalEnvironment:
    """Small local Git fixtures only; never starts Harbor/Docker/benchmark."""
    def __init__(self,root):
        self.root=root;self.calls=[];self.helper_calls=[];self.started=asyncio.Event()
    async def exec(self,command,**kwargs):
        (self.calls if kwargs.get("timeout_sec")==180 else self.helper_calls).append((command,kwargs));self.started.set()
        env=dict(os.environ,PYTHONDONTWRITEBYTECODE='1')
        env.update(kwargs.get('env') or {})
        env['PATH']=str(Path(sys.executable).parent)+os.pathsep+env['PATH']
        process=await asyncio.create_subprocess_shell(command,cwd=self.root,env=env,
            stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
        try:
            out,err=await asyncio.wait_for(process.communicate(),kwargs.get('timeout_sec',10))
        except (asyncio.CancelledError,TimeoutError):
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            await process.communicate();raise
        return NS(return_code=process.returncode,stdout=out.decode(),stderr=err.decode())


@pytest.fixture
def repo(tmp_path):
    root=tmp_path/'repo';root.mkdir();(root/'value.py').write_text('def value():\n    return "old"\n')
    for args in [['init','-q'],['add','value.py'],['-c','user.email=fixture@example.test','-c','user.name=Fixture','commit','-qm','fixture']]:
        subprocess.run(['git',*args],cwd=root,check=True,capture_output=True)
    return root


def agent(tmp_path,**kwargs):
    return ReactBashAgent(logs_dir=tmp_path,model_name='openai/qwen38-27b-chat',
        extra_env={'REACT_AGENT_BASE_URL':'http://inference.invalid/v1','REACT_AGENT_API_KEY':'private-fixture-key'},**kwargs)


def context():
    return NS(n_input_tokens=None,n_output_tokens=None,n_cache_tokens=None,cost_usd=None,metadata=None)
