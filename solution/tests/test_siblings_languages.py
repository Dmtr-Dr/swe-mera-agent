"""v90: the sibling check for languages beyond Go/Python/PHP (CPU only)."""
import asyncio
import importlib.util
import inspect
import json
import re
import subprocess
import sys
import time

import httpx
import pytest

from conftest import ROOT, LocalEnvironment, agent, context
from test_agent import response, transport
from custom_agent.react_bash_agent import SUBMIT_COMMAND
from custom_agent import sibling_check
from custom_agent.sibling_check import INTRODUCTION, candidates, changed_lines, definitions, is_source

V88 = ROOT.parent/'swe_mera_stage2_v88_dp2'  # previous version; not shipped in this repository

SAMPLES = {
    'src/store.ts': ('export class Store {\n  private value = 1;\n\n  public getValue(): number {\n    return 1;\n  }\n\n'
                     '  setValue(v: number) {\n    if (v) {\n      this.value = v;\n    }\n  }\n}\n\n'
                     'export async function readConfig(path: string) {\n  return path;\n}\n\n'
                     'export const writeConfig = async (path: string) => {\n  return path;\n};\n',
                     ['Store', 'getValue', 'setValue', 'readConfig', 'writeConfig']),
    'lib/parse.js': ('function parseArray(node) {\n  return [];\n}\n\nconst parseMap = function (node) {\n  return {};\n};\n'
                     '\nmodule.exports = { parseArray, parseMap };\nfor (const x of y) {\n}\n',
                     ['parseArray', 'parseMap']),
    'src/main/java/a/Codec.java': ('package a;\n\npublic class Codec {\n    @Override\n    public String encodeKey(String k) {\n'
                                   '        return k;\n    }\n\n    private static List<String> decodeKey(String k) {\n'
                                   '        String s = helper(k);\n        if (s == null) {\n            return null;\n'
                                   '        }\n        return new ArrayList<>();\n    }\n\n    abstract int size();\n}\n',
                                   ['Codec', 'encodeKey', 'decodeKey']),
    'Services/Reader.cs': ('namespace S {\n    public sealed class Reader {\n        public async Task<int> ReadXml(string p)\n'
                           '        {\n            var x = Load(p);\n            return 1;\n        }\n\n'
                           '        internal int ReadXls(string p) { return 2; }\n    }\n}\n',
                           ['Reader', 'ReadXml', 'ReadXls']),
    'core/src/Left.kt': ('package core\n\ndata class Pair(val a: Int)\n\nfun pushLeft(x: Int): Int {\n    return x\n}\n\n'
                         'suspend fun <T> List<T>.pushRight(x: Int) = x\n',
                         ['Pair', 'pushLeft', 'pushRight']),
    'src/lib.rs': ('pub struct Decoder;\n\nimpl Decoder {\n    pub fn get_array_node(&self) -> Option<u8> {\n        None\n'
                   '    }\n\n    pub(crate) async fn get_map_node(&self) -> Option<u8> {\n        None\n    }\n}\n',
                   ['Decoder', 'get_array_node', 'get_map_node']),
    'lib/cache.rb': ('module Cache\n  class Store\n    def read_value\n      1\n    end\n\n    def self.write_value(v)\n'
                     '      v\n    end\n  end\nend\n',
                     ['Cache', 'Store', 'read_value', 'write_value']),
    'src/list.c': ('#include <stdio.h>\n\nstatic int lpush_value(struct list *l, int v)\n{\n    return push(l, v);\n}\n\n'
                   'int rpush_value(struct list *l, int v) {\n    if (v) {\n        return 0;\n    }\n    return 1;\n}\n',
                   ['lpush_value', 'rpush_value']),
    'src/Shape.cpp': ('#include "shape.h"\n\ndouble Shape::areaX() const {\n    return 0;\n}\n\n'
                      'double Shape::areaY() const {\n    return compute(1);\n}\n',
                      ['Shape::areaX', 'Shape::areaY']),
    'Sources/App/Parser.swift': ('final class Parser {\n    public func parseLeft() -> Int { 0 }\n'
                                 '    func parseRight() -> Int { 1 }\n}\n',
                                 ['Parser', 'parseLeft', 'parseRight']),
    'src/main/scala/Io.scala': ('object Io {\n  def readAll(p: String): String = p\n  override def writeAll(p: String): Unit = ()\n}\n',
                                ['Io', 'readAll', 'writeAll']),
    'lib/app/worker.ex': ('defmodule App.Worker do\n  def start_link(a), do: a\n  defp stop_link(a), do: a\nend\n',
                          ['start_link', 'stop_link']),
    'lua/queue.lua': ('local M = {}\nfunction M.push_left(x)\n  return x\nend\nlocal function push_right(x)\n  return x\nend\n',
                      ['push_left', 'push_right']),
}


@pytest.mark.parametrize('path', sorted(SAMPLES))
def test_definitions_per_language(path):
    text, names = SAMPLES[path]
    assert [name for _, name in definitions(path, text)] == names


@pytest.mark.parametrize('path,changed,sibling', [
    ('src/store.ts', 'getValue', 'setValue'), ('lib/parse.js', 'parseArray', 'parseMap'),
    ('src/main/java/a/Codec.java', 'encodeKey', 'decodeKey'), ('Services/Reader.cs', 'ReadXml', 'ReadXls'),
    ('core/src/Left.kt', 'pushLeft', 'pushRight'), ('src/lib.rs', 'get_array_node', 'get_map_node'),
    ('lib/cache.rb', 'read_value', 'write_value'), ('src/list.c', 'lpush_value', 'rpush_value'),
    ('src/Shape.cpp', 'Shape::areaX', 'Shape::areaY'),
])
def test_changed_function_and_sibling_per_language(path, changed, sibling):
    text, _ = SAMPLES[path]
    line = next(i for i, l in enumerate(text.splitlines(), 1) if re.search(r'\b' + re.escape(changed.split('::')[-1]) + r'\b', l))
    got_changed, found = candidates(path, text, {line + 1})
    assert got_changed == [changed] and (sibling, changed) in found


def test_tests_generated_and_vendored_files_are_not_source():
    for path in ['src/store.test.ts', 'src/store.spec.js', 'src/__tests__/a.js', 'types/index.d.ts',
                 'dist/app.min.js', 'node_modules/x/index.js', 'src/test/java/a/CodecTest.java', 'CodecTests.cs',
                 'spec/cache_spec.rb', 'target/debug/build.rs', 'repro.ts', 'scratch_check.java']:
        assert not is_source(path), path
    for path in ['src/store.ts', 'src/main/java/a/Codec.java', 'src/lib.rs', 'lib/cache.rb', 'README.md']:
        assert is_source(path) == (path != 'README.md'), path


def _v88_module():
    spec = importlib.util.spec_from_file_location('v88_sibling_check', V88/'example_stage2/custom_agent/sibling_check.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(not V88.exists(), reason='needs the v88 source tree used during development')
def test_go_python_php_behaviour_is_v88():
    old = _v88_module()
    # the v63 patterns, filter and texts are kept as they were
    assert {k: v.pattern for k, v in old._DEFINITION.items()} == {k: v.pattern for k, v in sibling_check._DEFINITION.items()}
    assert old._NOT_SOURCE.pattern == sibling_check._NOT_SOURCE.pattern and old.INTRODUCTION == INTRODUCTION
    for name in ('is_sibling', 'parts', 'candidates', 'format_note'):
        assert inspect.getsource(getattr(old, name)) == inspect.getsource(getattr(sibling_check, name)), name
    assert inspect.getsource(old.SiblingCheck) == inspect.getsource(sibling_check.SiblingCheck)
    # same results on Go/Python/PHP paths, including a Go file under build/ (v88 counted it)
    for path in ['build/gen.go', 'decode_test.go', 'tests/x.py', 'pkg/a.go', 'src/Reader.php', 'src/ReaderTest.php',
                 'zz_tmp.go', 'vendor/x/a.php', 'app/models.py', 'test_app.py', 'notes.md', 'web/app.ts']:
        expected = bool(old._extension(path)) and not old._NOT_SOURCE.search(path)
        if path != 'web/app.ts':
            assert is_source(path) == expected, path
    text = ('package yaml\n\nfunc (d *Decoder) getMapNode(node Node) (MapNode, error) {\n\treturn nil, nil\n}\n\n'
            'func (d *Decoder) getArrayNode(node Node) (ArrayNode, error) {\n\treturn nil, nil\n}\n' + 'x' * 400 + '\n')
    assert definitions('decode.go', text) == old.definitions('decode.go', text)


def test_long_lines_do_not_backtrack():
    line = 'int ' + 'a' * 5000 + ' ' + '(' * 50
    started = time.monotonic()
    assert definitions('x.c', line + '\n' + 'x' * 299) == []
    assert definitions('x.java', ('public ' * 2000) + 'foo(') == []
    assert time.monotonic() - started < 1


def test_diff_in_a_typescript_file_reaches_the_note():
    diff = ('diff --git a/src/store.ts b/src/store.ts\n--- a/src/store.ts\n+++ b/src/store.ts\n'
            '@@ -4,3 +4,3 @@ export class Store {\n   public getValue(): number {\n-    return 1;\n+    return 2;\n   }\n'
            'diff --git a/src/store.test.ts b/src/store.test.ts\n--- a/src/store.test.ts\n+++ b/src/store.test.ts\n'
            '@@ -1 +1,2 @@\n+// x\n it("a", () => {});\n')
    touched = changed_lines(diff)
    assert touched == {'src/store.ts': {5}}  # a replaced line marks its new-side number
    changed, found = candidates('src/store.ts', SAMPLES['src/store.ts'][0], touched['src/store.ts'])
    assert changed == ['getValue'] and found == [('setValue', 'getValue')]
    note = sibling_check.format_note([('src/store.ts', 'setValue', 'getValue')])
    assert INTRODUCTION in note and '- src/store.ts: setValue (like getValue)' in note


def test_checkpoint_lists_a_rust_sibling(repo, tmp_path, monkeypatch):
    (repo/'lib.rs').write_text(SAMPLES['src/lib.rs'][0])
    subprocess.run(['git', 'add', 'lib.rs'], cwd=repo, check=True)
    subprocess.run(['git', '-c', 'user.email=f@example.test', '-c', 'user.name=F', 'commit', '-qm', 'rs'],
                   cwd=repo, check=True)
    edit = "python3 -c \"import pathlib; p = pathlib.Path('lib.rs'); p.write_text(p.read_text().replace('None\\n    }\\n\\n    pub(crate)', 'Some(1)\\n    }\\n\\n    pub(crate)'))\""
    payloads = []
    actions = iter([edit, SUBMIT_COMMAND, 'pwd', SUBMIT_COMMAND])

    async def handler(request):
        payloads.append(json.loads(request.content))
        return httpx.Response(200, json=response(next(actions)))
    transport(monkeypatch, handler)
    a = agent(tmp_path/'logs')
    asyncio.run(a.run('Fix get_array_node.', LocalEnvironment(repo), context()))
    trace = json.loads((a.logs_dir/'react-bash-trajectory.json').read_text())
    text = [m['content'] for m in payloads[-1]['messages'] if m['role'] == 'tool'
            and str(m.get('content')).startswith('Submission deferred once')][-1]
    assert INTRODUCTION in text and '- lib.rs: get_map_node (like get_array_node)' in text
    assert trace['sibling_check']['changed'] == ['lib.rs:get_array_node'] and trace['stop_reason'] == 'submitted'
