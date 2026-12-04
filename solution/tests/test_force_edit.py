"""Forced first edit at the edit deadline (v58), with a mocked model (CPU only)."""
import asyncio
import json

import httpx

from conftest import LocalEnvironment, agent, context
from test_agent import response, transport
from custom_agent.react_bash_agent import SUBMIT_COMMAND
import custom_agent.edit_budget as budget

ISSUE = 'Repair value() to return fixed'
EDIT = 'python3 -c "from pathlib import Path; p=Path(\'value.py\'); p.write_text(p.read_text().replace(\'old\',\'fixed\'))"'


def run_script(monkeypatch, tmp_path, environment, actions, contents=None):
    payloads = []
    actions = iter(actions)
    contents = iter(contents or [])

    async def handler(request):
        payloads.append(json.loads(request.content))
        reply = response(next(actions))
        text = next(contents, None)
        if text:
            reply['choices'][0]['message']['content'] = text
        return httpx.Response(200, json=reply)
    transport(monkeypatch, handler)
    monkeypatch.setitem(budget.BUDGET_CONFIGURATION, 'edit_by', 3)
    a = agent(tmp_path/'logs')
    asyncio.run(a.run(ISSUE, environment, context()))
    return payloads, json.loads((a.logs_dir/'react-bash-trajectory.json').read_text())


def demands(payload):
    return [m['content'] for m in payload['messages'] if m['role'] == 'user' and 'Your NEXT command' in m['content']]


def test_demand_is_a_user_message_quoting_the_agent_at_most_twice(repo, tmp_path, monkeypatch):
    actions = ['echo x > reproduce_issue.py', 'ls', 'pwd', 'ls -a', 'pwd -P', 'ls', SUBMIT_COMMAND, SUBMIT_COMMAND]
    contents = [None, 'Now I understand the issue: value() returns old in value.py.']
    payloads, trace = run_script(monkeypatch, tmp_path, LocalEnvironment(repo), actions, contents)
    found = demands(payloads[-1])
    assert len(found) == 2 and found[0].startswith('Exploration budget used (3 of 120 calls)')
    assert 'Your latest diagnosis (step 2): "Now I understand the issue: value() returns old in value.py."' in found[0]
    assert trace['force_edit']['prompts'] == [3, 4] and trace['steps'][2]['force_edit'] is True
    roles = [m['role'] for m in payloads[3]['messages']]
    assert roles[-2:] == ['tool', 'user']


def test_no_demand_once_the_source_changed(repo, tmp_path, monkeypatch):
    payloads, trace = run_script(monkeypatch, tmp_path, LocalEnvironment(repo),
                                 [EDIT, 'ls', 'pwd', 'ls -a', SUBMIT_COMMAND, SUBMIT_COMMAND])
    assert not demands(payloads[-1])
    assert trace['force_edit']['edited_at'] == 3 and trace['force_edit']['prompts'] == []


def test_failed_check_never_breaks_the_run(repo, tmp_path, monkeypatch):
    class Broken(LocalEnvironment):
        async def exec(self, command, **kwargs):
            if command.startswith('git --no-optional-locks status --porcelain'):
                raise RuntimeError('status failed')
            return await super().exec(command, **kwargs)
    payloads, trace = run_script(monkeypatch, tmp_path, Broken(repo), ['ls', 'pwd', 'ls -a', 'pwd -P',
                                                                       SUBMIT_COMMAND, SUBMIT_COMMAND])
    assert not demands(payloads[-1]) and trace['force_edit']['errors'] >= 1 and trace['stop_reason'] == 'submitted'
