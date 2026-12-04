"""Instruction rewrite (v53): methodology replaced, issue and constraints kept, with a mocked model (CPU only)."""
import asyncio
import json

import httpx

from conftest import LocalEnvironment, agent, context
from test_agent import response, transport
from custom_agent.react_bash_agent import SUBMIT_COMMAND
from custom_agent.instruction_rewrite import ENVIRONMENT_LINE

TEMPLATE = ('<issue_description>\nvalue() returns old\n</issue_description>\n\n'
            'Can you help me implement the necessary changes?\n'
            "Also the development python environment is already set up for you (i.e., all dependencies "
            "already installed), so you don't need to install other packages.\n\n"
            'Follow these phases to resolve the issue:\n\nPhase 1. READING: read the problem\n'
            'Phase 6. FIX IMPLEMENTATION: Edit the source code.\n\n'
            'Be thorough in your exploration, testing, and reasoning.\n\n'
            'IMPORTANT CONSTRAINTS:\n- ONLY modify files within the /testbed directory\n')
PLAIN = '<issue_description>\nvalue() returns old\n</issue_description>'


def run_script(monkeypatch, tmp_path, repo, instruction):
    payloads = []
    actions = iter([SUBMIT_COMMAND, SUBMIT_COMMAND])

    async def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=response(next(actions)))
    transport(monkeypatch, handler)
    a = agent(tmp_path/'logs')
    asyncio.run(a.run(instruction, LocalEnvironment(repo), context()))
    return payloads, json.loads((a.logs_dir/'react-bash-trajectory.json').read_text())


def test_methodology_is_replaced_and_the_rest_is_kept(repo, tmp_path, monkeypatch):
    payloads, trace = run_script(monkeypatch, tmp_path, repo, TEMPLATE)
    text = payloads[0]['messages'][1]['content']
    assert 'Phase 1. READING' not in text and 'Be thorough' not in text and 'already installed' not in text
    assert 'How to work (you have at most 120 tool calls' in text and ENVIRONMENT_LINE in text
    assert text.startswith('<issue_description>\nvalue() returns old\n</issue_description>')
    assert text.endswith('IMPORTANT CONSTRAINTS:\n- ONLY modify files within the /testbed directory\n')
    assert all(p['messages'][1]['content'] == text for p in payloads)
    assert trace['instruction_rewritten'] is True and trace['stop_reason'] == 'submitted'


def test_instruction_without_the_template_is_unchanged(repo, tmp_path, monkeypatch):
    payloads, trace = run_script(monkeypatch, tmp_path, repo, PLAIN)
    assert payloads[0]['messages'][1]['content'] == PLAIN and trace['instruction_rewritten'] is False
