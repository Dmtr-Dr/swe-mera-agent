"""Sibling check at the submit checkpoint (v63), with a mocked model (CPU only)."""
import asyncio
import json

import httpx

from conftest import LocalEnvironment, agent, context
from test_agent import response, transport
from custom_agent.react_bash_agent import SUBMIT_COMMAND
from custom_agent.sibling_check import INTRODUCTION, candidates, changed_lines, is_sibling, parts

GO = ('package yaml\n\nfunc (d *Decoder) getMapNode(node Node) (MapNode, error) {\n\treturn nil, nil\n}\n\n'
      'func (d *Decoder) getArrayNode(node Node) (ArrayNode, error) {\n\treturn nil, nil\n}\n\n'
      'func decodeValue() {}\n')
PY = ('class Store:\n    def get_value(self):\n        return "old"\n\n    def set_value(self, v):\n'
      '        self.v = v\n\n    def helper(self):\n        pass\n')
EDIT = "python3 -c \"import pathlib; p = pathlib.Path('store.py'); p.write_text(p.read_text().replace('\\\"old\\\"', '\\\"new\\\"'))\""


def test_names_differing_by_one_part_or_letter():
    assert parts('getArrayNode') == ['get', 'array', 'node'] and parts('read_xml_style') == ['read', 'xml', 'style']
    assert is_sibling('getArrayNode', 'getMapNode') and is_sibling('get_value', 'set_value')
    assert is_sibling('RPUSHX', 'LPUSHX') and is_sibling('ReaderXls', 'ReaderXml')
    assert not is_sibling('getArrayNode', 'getArrayNode') and not is_sibling('getArrayNode', 'decodeValue')
    assert not is_sibling('len', 'cap') and not is_sibling('getNode', 'getArrayNode')


def test_changed_function_and_its_sibling_from_a_diff():
    diff = ('diff --git a/decode.go b/decode.go\n--- a/decode.go\n+++ b/decode.go\n'
            '@@ -7,3 +7,4 @@ func (d *Decoder) getMapNode(node Node) (MapNode, error) {\n'
            ' func (d *Decoder) getArrayNode(node Node) (ArrayNode, error) {\n'
            '-\treturn nil, nil\n+\tif node == nil {\n+\t\treturn nil, nil\n+\t}\n'
            'diff --git a/decode_test.go b/decode_test.go\n--- a/decode_test.go\n+++ b/decode_test.go\n'
            '@@ -1 +1,2 @@\n+// scratch\n package yaml\n'
            'diff --git a/zz_tmp.go b/zz_tmp.go\n--- /dev/null\n+++ b/zz_tmp.go\n@@ -0,0 +1 @@\n+package yaml\n')
    touched = changed_lines(diff)
    assert touched == {'decode.go': {8, 9, 10}}  # test and scratch files are not source
    changed, found = candidates('decode.go', GO, touched['decode.go'])
    assert changed == ['getArrayNode'] and found == [('getMapNode', 'getArrayNode')]


def run_script(monkeypatch, tmp_path, repo, actions):
    payloads = []
    actions = iter(actions)

    async def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=response(next(actions)))
    transport(monkeypatch, handler)
    a = agent(tmp_path/'logs')
    asyncio.run(a.run('Fix get_value.', LocalEnvironment(repo), context()))
    return payloads, json.loads((a.logs_dir/'react-bash-trajectory.json').read_text())


def checkpoint_text(payloads):
    return [m['content'] for m in payloads[-1]['messages'] if m['role'] == 'tool'
            and str(m.get('content')).startswith('Submission deferred once')][-1]


def test_sibling_of_the_changed_function_is_listed_at_the_checkpoint(repo, tmp_path, monkeypatch):
    (repo/'store.py').write_text(PY)
    import subprocess
    subprocess.run(['git', 'add', 'store.py'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.email=f@example.test', '-c', 'user.name=F', 'commit', '-qm', 'store'],
                   cwd=repo, check=True)
    payloads, trace = run_script(monkeypatch, tmp_path, repo, [EDIT, SUBMIT_COMMAND, 'pwd', SUBMIT_COMMAND])
    text = checkpoint_text(payloads)
    assert INTRODUCTION in text and '- store.py: set_value (like get_value)' in text
    assert 'helper' not in text.split(INTRODUCTION)[1]
    assert trace['sibling_check']['changed'] == ['store.py:get_value']
    assert trace['sibling_check']['siblings'] == ['store.py:set_value']
    assert trace['steps'][1]['sibling_check'] is True and trace['stop_reason'] == 'submitted'
    assert sum(INTRODUCTION in str(m.get('content')) for m in payloads[-1]['messages']) == 1


def test_no_source_change_keeps_the_plain_checkpoint(repo, tmp_path, monkeypatch):
    payloads, trace = run_script(monkeypatch, tmp_path, repo, ['ls', SUBMIT_COMMAND, 'pwd', SUBMIT_COMMAND])
    assert 'Sibling check' not in checkpoint_text(payloads)
    assert trace['steps'][1]['sibling_check'] is False and trace['stop_reason'] == 'submitted'


def test_a_failing_file_read_still_gives_the_introduction(repo, tmp_path, monkeypatch):
    from custom_agent import sibling_check

    def broken(*args, **kwargs):
        raise RuntimeError('boom')
    monkeypatch.setattr(sibling_check, 'candidates', broken)
    (repo/'value.py').write_text('def value():\n    return "new"\n')
    payloads, trace = run_script(monkeypatch, tmp_path, repo, ['ls', SUBMIT_COMMAND, 'pwd', SUBMIT_COMMAND])
    text = checkpoint_text(payloads)
    assert text.endswith(INTRODUCTION) and trace['sibling_check']['errors'] == 1
