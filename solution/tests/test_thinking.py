"""Per-request thinking control with a mocked model (CPU only)."""
import asyncio
import json

import httpx
import pytest

from conftest import LocalEnvironment, ROOT, agent, context
from test_agent import response, transport
from custom_agent.react_bash_agent import SAMPLING, SUBMIT_COMMAND
import custom_agent.thinking_policy as policy

VARIANT = json.loads((ROOT/'variant.json').read_text())
MODE = VARIANT['thinking']['mode']
ISSUE = 'Repair value() to return fixed'


def run_script(monkeypatch, tmp_path, repo, replies, **agent_kwargs):
    payloads = []
    replies = iter(replies)

    async def handler(request):
        payloads.append(json.loads(request.content))
        reply = next(replies)
        return httpx.Response(200, json=reply if isinstance(reply, dict) else response(reply, reasoning='think'))
    transport(monkeypatch, handler)
    a = agent(tmp_path/'logs', **agent_kwargs)
    asyncio.run(a.run(ISSUE, LocalEnvironment(repo), context()))
    trace = json.loads((a.logs_dir/'react-bash-trajectory.json').read_text())
    return payloads, trace


def thinking(payload):
    return payload.get('chat_template_kwargs') == {'enable_thinking': True, 'preserve_thinking': True}


def assert_plain_is_v9(payload):
    assert 'chat_template_kwargs' not in payload
    assert all(payload[k] == v for k, v in SAMPLING.items()) and payload['max_tokens'] == 8192


def assert_thinking(payload):
    assert thinking(payload)
    assert payload['temperature'] == VARIANT['thinking']['temperature']
    assert payload['top_p'] == 0.95 and payload['top_k'] == 20 and payload['repetition_penalty'] == 1.0
    assert payload['max_tokens'] == policy.THINKING_CONFIG['max_tokens']


def test_sampling_constant_and_server_default_are_v9():
    assert SAMPLING == {'temperature': 0.7, 'top_p': 0.8, 'top_k': 20, 'repetition_penalty': 1.05}
    args = json.loads(next(l[4:] for l in (ROOT/'example_stage2/inference/Dockerfile').read_text().splitlines()
                           if l.startswith('CMD ')))
    defaults = json.loads(args[args.index('--default-chat-template-kwargs')+1])
    # Thinking is off on the server and enabled per request; other template keys
    # (Nanbeige's tool_call_format in v50) come from the inference parent.
    assert defaults['enable_thinking'] is False and defaults['preserve_thinking'] is False


def test_step_schedule(repo, tmp_path, monkeypatch):
    actions = ['ls', 'pwd'] * 12 + [SUBMIT_COMMAND, SUBMIT_COMMAND]
    payloads, trace = run_script(monkeypatch, tmp_path, repo, actions)
    flags = [thinking(p) for p in payloads]
    if MODE == 'all':
        assert all(flags)
        for p in payloads:
            assert_thinking(p)
    else:
        plan = policy.THINKING_CONFIG['plan_steps']
        assert flags[:plan] == [True]*plan
        for p in payloads[:plan]:
            assert_thinking(p)
        assert not flags[plan]
        assert_plain_is_v9(payloads[plan])
        # The baseline fingerprint is taken after step 1; 15 unchanged steps later
        # (step 17, index 16) exactly one thinking step follows.
        stall = policy.THINKING_CONFIG['stall_steps']
        assert [i for i, f in enumerate(flags[:-1]) if f and i >= plan] == [stall + 1]
        assert trace['steps'][stall + 1]['thinking']['reason'] == 'stalled'
        # The request right after the first-submit checkpoint thinks.
        assert flags[-1]
    assert trace['thinking_stats']['thinking_steps'] == sum(flags)
    assert all('thinking' in step for step in trace['steps'])


def test_deadline_turns_thinking_off(repo, tmp_path, monkeypatch):
    monkeypatch.setitem(policy.THINKING_CONFIG, 'deadline_sec', 0)
    payloads, trace = run_script(monkeypatch, tmp_path, repo, ['ls', SUBMIT_COMMAND, SUBMIT_COMMAND])
    assert not any(thinking(p) for p in payloads)
    for p in payloads:
        assert_plain_is_v9(p)
    assert trace['steps'][0]['thinking']['reason'] == 'deadline'


def test_truncated_thinking_falls_back_to_plain(repo, tmp_path, monkeypatch):
    truncated = response(None, finish='length', reasoning='very long')
    payloads, trace = run_script(monkeypatch, tmp_path, repo, [truncated, 'ls', SUBMIT_COMMAND, SUBMIT_COMMAND])
    assert thinking(payloads[0]) and not thinking(payloads[1])
    assert trace['steps'][1]['thinking']['reason'] == 'after_truncation'


def test_all_reasoning_is_replayed_append_only(repo, tmp_path, monkeypatch):
    payloads, _ = run_script(monkeypatch, tmp_path, repo, ['ls', 'pwd', 'ls -a', 'pwd -P', SUBMIT_COMMAND, SUBMIT_COMMAND])
    last = payloads[-1]['messages']
    assistants = [m for m in last if m['role'] == 'assistant']
    assert assistants and all(m.get('reasoning_content') == 'think' for m in assistants)
    # every earlier request is an exact prefix of the next one (stable KV-cache prefix)
    for before, after in zip(payloads, payloads[1:]):
        assert after['messages'][:len(before['messages'])] == before['messages']


def test_after_overflow_only_recent_reasoning_is_replayed(tmp_path):
    from conftest import agent
    from test_agent import history
    a = agent(tmp_path)
    messages = history(10)
    for m in messages:
        if m['role'] == 'assistant':
            m['reasoning_content'] = 'think'
    full = a._request_messages(messages)
    assert all(m.get('reasoning_content') == 'think' for m in full if m['role'] == 'assistant')
    a._compact_history = True
    bounded = a._request_messages(messages)
    assistants = [m for m in bounded if m['role'] == 'assistant']
    keep = policy.THINKING_CONFIG['keep_reasoning_steps']
    assert all('reasoning_content' not in m for m in assistants[:-keep])
    assert all(m.get('reasoning_content') == 'think' for m in assistants[-keep:])


def test_fingerprint_failure_never_breaks_the_run(repo, tmp_path, monkeypatch):
    async def broken(self):
        return None
    monkeypatch.setattr(policy.ThinkingPolicy, '_fingerprint', broken)
    payloads, trace = run_script(monkeypatch, tmp_path, repo, ['ls', SUBMIT_COMMAND, SUBMIT_COMMAND])
    assert trace['stop_reason'] == 'submitted'
