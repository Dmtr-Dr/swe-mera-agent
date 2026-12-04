"""End-to-end wiring of v3x hints with a mocked model (CPU only)."""
import asyncio
import json
from pathlib import Path
import subprocess

import httpx
import pytest

from conftest import LocalEnvironment, ROOT, agent, context
from test_agent import response, transport
from custom_agent.react_bash_agent import SUBMIT_COMMAND

FEATURES = set(json.loads((ROOT/'variant.json').read_text()).get('features', []))
ISSUE = ('<uploaded_files>\n/testbed\n</uploaded_files>\n<issue_description>\n'
         'Calling `value()` in value.py returns "old" but should return fixed.\n</issue_description>\n')


def scripted(monkeypatch, actions):
    payloads = []
    actions = iter(actions)

    async def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=response(next(actions)))
    transport(monkeypatch, handler)
    return payloads


def tool_outputs(payloads):
    return [m['content'] for m in payloads[-1]['messages'] if m['role'] == 'tool']


def checkpoint_text(payloads):
    return next(t for t in tool_outputs(payloads) if t.startswith('Submission deferred once'))


def edit(old, new, path='value.py'):
    return (f'python3 -c "from pathlib import Path; p=Path(\'{path}\'); '
            f'p.write_text(p.read_text().replace(\'{old}\',\'{new}\'))"')


def test_first_user_message_brief(repo, tmp_path, monkeypatch):
    payloads = scripted(monkeypatch, [SUBMIT_COMMAND, SUBMIT_COMMAND])
    asyncio.run(agent(tmp_path/'logs').run(ISSUE, LocalEnvironment(repo), context()))
    first_user = payloads[0]['messages'][1]['content']
    if 'brief' in FEATURES:
        assert first_user.startswith(ISSUE) and 'Repository pointers' in first_user and 'value.py' in first_user
        # The brief stays in the first user message on every later request.
        assert all(p['messages'][1]['content'] == first_user for p in payloads)
        assert (tmp_path/'logs/hints.jsonl').exists()
    else:
        assert first_user == ISSUE


def test_checkpoint_hygiene(repo, tmp_path, monkeypatch):
    payloads = scripted(monkeypatch, ['echo scratch > reproduce_bug.py', edit('old', 'fixed'),
                                      SUBMIT_COMMAND, 'ls', SUBMIT_COMMAND])
    asyncio.run(agent(tmp_path/'logs').run(ISSUE, LocalEnvironment(repo), context()))
    text = checkpoint_text(payloads)
    if 'hygiene' in FEATURES:
        assert 'Automatic pre-submission hygiene' in text and 'reproduce_bug.py' in text
        assert not (repo/'reproduce_bug.py').exists()
        assert 'reproduce_bug.py' not in text.split('status_including_new_files')[1].split('Automatic')[0]
    else:
        assert 'Automatic pre-submission hygiene' not in text and (repo/'reproduce_bug.py').exists()
    assert 'fixed' in (repo/'value.py').read_text()


def test_final_hygiene_on_max_steps(repo, tmp_path, monkeypatch):
    scripted(monkeypatch, ['echo scratch > debug_run.py', 'ls'])
    asyncio.run(agent(tmp_path/'logs', max_steps=2).run(ISSUE, LocalEnvironment(repo), context()))
    assert (repo/'debug_run.py').exists() is ('hygiene' not in FEATURES)


def test_checkpoint_siblings(repo, tmp_path, monkeypatch):
    shared = '    result = normalize_value(raw_input_value)\n'
    (repo/'value.py').write_text('def value(raw_input_value):\n' + shared + '    return result\n')
    (repo/'other.py').write_text('def other(raw_input_value):\n' + shared + '    return result\n')
    subprocess.run(['git', 'add', '-A'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.email=f@e.t', '-c', 'user.name=F', 'commit', '-qm', 'two'], cwd=repo, check=True)
    payloads = scripted(monkeypatch, [edit('normalize_value', 'normalize_safe'), SUBMIT_COMMAND, SUBMIT_COMMAND])
    asyncio.run(agent(tmp_path/'logs').run(ISSUE, LocalEnvironment(repo), context()))
    text = checkpoint_text(payloads)
    if 'siblings' in FEATURES:
        assert 'Possible sibling code' in text and 'other.py:2' in text
    else:
        assert 'Possible sibling code' not in text


def test_hint_failure_never_breaks_the_run(repo, tmp_path, monkeypatch):
    import custom_agent.react_bash_agent as module
    if not hasattr(module, 'Hints'):
        pytest.skip('no hints in this variant')
    import custom_agent.repo_hints as rh

    async def broken(*args, **kwargs):
        raise RuntimeError('boom')
    for name in ('issue_brief', 'sibling_report', 'hygiene'):
        monkeypatch.setattr(rh, name, broken)
    scripted(monkeypatch, [edit('old', 'fixed'), SUBMIT_COMMAND, SUBMIT_COMMAND])
    a = agent(tmp_path/'logs')
    asyncio.run(a.run(ISSUE, LocalEnvironment(repo), context()))
    trace = json.loads((a.logs_dir/'react-bash-trajectory.json').read_text())
    assert trace['stop_reason'] == 'submitted'
