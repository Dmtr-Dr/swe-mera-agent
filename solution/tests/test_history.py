"""Wider replayed history (v55): defaults and request shape, CPU only."""
import json

from conftest import ROOT, agent
from test_agent import history


def assistants(messages):
    return [m for m in messages if m['role'] == 'assistant']


def test_every_turn_up_to_the_window_is_replayed_without_omission(tmp_path):
    a = agent(tmp_path)
    bounded = a._request_messages(history(30))
    assert len(assistants(bounded)) == 30 and 'omitted' not in bounded[0]['content']
    tools = [m for m in bounded if m['role'] == 'tool']
    assert all('characters omitted' not in m['content'] for m in tools)  # v82: append-only, full outputs


def test_older_turns_beyond_the_window_are_still_dropped(tmp_path):
    a = agent(tmp_path)
    bounded = a._request_messages(history(a.max_history_steps + 5))
    kept = assistants(bounded)
    assert len(kept) == a.max_history_steps and 'omitted' in bounded[0]['content']
    assert kept[0]['tool_calls'][0]['id'] == '5'


def test_configuration_records_the_window(tmp_path):
    variant = json.loads((ROOT/'variant.json').read_text())
    assert agent(tmp_path).configuration()['max_history_steps'] == variant['max_history_steps']
