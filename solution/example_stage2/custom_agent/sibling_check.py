"""Sibling code paths, listed at the submit checkpoint (v63).

In r25 (v59 on qwen3.8-27b) no failed attempt was left without a source
edit any more; 6 of 25 failures fixed the path the issue names and missed a
parallel one the tests also check (go-004: getArrayNode fixed, getMapNode
not; php-019: the Xls reader fixed, the Html and Xml readers not). At the one
existing checkpoint the harness finds the functions the diff changes and the
functions defined in the same files whose names differ by one part
(getArrayNode / getMapNode, RPUSHX / LPUSHX), and appends them with a short
request to check parallel paths. Plain text rules, no model call; a failure
only means no note.

v90: the same check for JS/TS, Java, Kotlin, C#, Scala, Swift, Rust, Ruby,
C/C++, Elixir and Lua (Stage III adds two unknown languages). Go, Python and
PHP keep the v63 patterns and filters byte for byte.
"""
from __future__ import annotations

import re
import shlex
from typing import Any

SIBLING_CONFIGURATION = {"max_files": 6, "max_candidates": 8, "max_file_chars": 400000, "timeout_sec": 10}

_DEFINITION = {
    ".go": re.compile(r"^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*[\[(]"),
    ".py": re.compile(r"^\s*(?:async\s+)?(?:def|class)\s+([A-Za-z_]\w*)\s*[(:]"),
    ".php": re.compile(r"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*function\s+&?([A-Za-z_]\w*)\s*\("),
}
_NOT_SOURCE = re.compile(r"(^|/)(tests?|testing|spec|__tests__|vendor)/|_test\.go$|(^|/)test_[^/]*\.py$|_test\.py$|"
                         r"Test\.php$|(^|/)(zz_|tmp|_tmp|repro|debug|scratch)[^/]*$")

# v90: Stage III adds two unknown languages (about 24 of the 60 private tasks); until v88 the check
# was silent there. Line patterns for the common ones; the first non-empty group is the name. Go,
# Python and PHP keep exactly the v63 patterns and filters above. Lines longer than
# _MAX_LINE_CHARS are skipped for the new languages (no backtracking on minified code), and a
# definition must not be a control statement or a call.
_KEYWORD = (r"(?!(?:if|for|foreach|while|switch|catch|return|new|else|do|try|throw|sizeof|typeof|await|"
            r"yield|using|lock|fixed|when|match|elif|unless|until|case|delete|function|super|this)\b)")
_JS = re.compile(
    r"^\s*(?:export\s+(?:default\s+)?)?(?:declare\s+)?(?:"
    r"(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)\s*[<(]"
    r"|(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)"
    r"|(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*(?::[^=]+)?=\s*(?:async\s+)?"
    r"(?:function\b|\([^)]*\)\s*(?::[^=]+)?=>|[A-Za-z_$][\w$]*\s*=>)"
    r"|(?:(?:public|private|protected|static|async|readonly|override|abstract|get|set)\s+)*\*?" + _KEYWORD
    + r"([A-Za-z_$][\w$]*)\s*(?:<[^>]*>)?\([^)]*\)\s*(?::\s*[^{]+)?\{\s*$)")
_JAVA_LIKE = re.compile(
    r"^\s*(?:@\w+(?:\([^)]*\))?\s+)*(?:"
    r"(?:(?:public|private|protected|internal|static|final|abstract|sealed|partial|data|open)\s+)*"
    r"(?:class|interface|enum|record|struct)\s+([A-Za-z_]\w*)"
    r"|(?:(?:public|private|protected|internal|static|final|abstract|synchronized|native|override|virtual|"
    r"sealed|async|extern|unsafe|partial|default|strictfp)\s+)*(?:<[^>]+>\s+)?" + _KEYWORD
    + r"[\w<>\[\],.?]+\s+" + _KEYWORD + r"([A-Za-z_]\w*)\s*\((?!.*;\s*$))")
_DEFINITION_EXTRA = {
    ".js": _JS, ".jsx": _JS, ".mjs": _JS, ".cjs": _JS, ".ts": _JS, ".tsx": _JS, ".mts": _JS, ".cts": _JS,
    ".java": _JAVA_LIKE, ".cs": _JAVA_LIKE,
    ".kt": re.compile(r"^\s*(?:@\w+\s+)*(?:(?:public|private|protected|internal|override|open|abstract|final|"
                      r"suspend|inline|operator|infix|tailrec|external|data|sealed|enum|annotation|inner)\s+)*"
                      r"(?:fun\s+(?:<[^>]+>\s*)?(?:[\w.<>?]+\.)?([A-Za-z_]\w*)\s*\("
                      r"|(?:class|interface|object)\s+([A-Za-z_]\w*))"),
    ".scala": re.compile(r"^\s*(?:(?:override|private|protected|final|implicit|lazy|sealed|abstract|case)\s+)*"
                         r"(?:def\s+([A-Za-z_]\w*)|(?:class|object|trait)\s+([A-Za-z_]\w*))"),
    ".swift": re.compile(r"^\s*(?:@\w+\s+)*(?:(?:public|private|fileprivate|internal|open|static|class|final|"
                         r"override|mutating|convenience|required)\s+)*"
                         r"(?:func\s+([A-Za-z_]\w*)|(?:class|struct|enum|protocol|extension)\s+([A-Za-z_]\w*))"),
    ".rs": re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:(?:const|async|unsafe|default)\s+)*(?:extern\s+\"[^\"]*\"\s+)?"
                      r"(?:fn\s+([A-Za-z_]\w*)|(?:struct|enum|trait)\s+([A-Za-z_]\w*))"),
    ".rb": re.compile(r"^\s*(?:def\s+(?:self\.)?([A-Za-z_]\w*[!?=]?)|(?:class|module)\s+([A-Z]\w*))"),
    ".ex": re.compile(r"^\s*(?:defp?|defmacrop?)\s+([a-z_]\w*[!?]?)"),
    ".lua": re.compile(r"^\s*(?:local\s+)?function\s+(?:[\w.]+[.:])?([A-Za-z_]\w*)\s*\("),
}
_C_LIKE = re.compile(r"^(?:[A-Za-z_][\w:<>,*&\s]*?[\s*&])" + _KEYWORD
                     + r"((?:[A-Za-z_]\w*::)*~?[A-Za-z_]\w*)\s*\([^;]*$")
for _ext in (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh"):
    _DEFINITION_EXTRA[_ext] = _C_LIKE
_DEFINITION_EXTRA[".exs"] = _DEFINITION_EXTRA[".ex"]
_DEFINITION_EXTRA[".kts"] = _DEFINITION_EXTRA[".kt"]
_NOT_SOURCE_EXTRA = re.compile(r"(^|/)(tests?|testing|spec|specs|__tests__|vendor|node_modules|target|build|dist|"
                               r"src/test|third_party|external)/|\.(test|spec)\.[cm]?[jt]sx?$|\.d\.[cm]?ts$|"
                               r"\.min\.js$|Tests?\.(java|kt|cs|scala|swift)$|Spec\.(scala|kt)$|_spec\.rb$|"
                               r"_test\.(rb|exs|rs|lua|c|cc|cpp)$|(^|/)(zz_|tmp|_tmp|repro|debug|scratch)[^/]*$")
_MAX_LINE_CHARS = 300
_FILE = re.compile(r"^diff --git a/(\S+) b/(\S+)$")
_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
_PARTS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+")

# r26 go-004: with "check whether the same fault exists" the agent saw getMapNode reject the tag
# that the fixed getArrayNode now accepts, called it "inconsistent", and kept it because it did not
# panic. The request is about consistent handling of the same input, not about the same symptom.
INTRODUCTION = (
    "Sibling check: a fix is often incomplete when parallel code handles the same input differently, "
    "such as the other branch of the same switch, the paired function (get/set, read/write, map/array, "
    "left/right) or the same logic for another format or backend. For each function you changed, check "
    "how its siblings treat the input your fix now handles. If a sibling rejects, mishandles or treats "
    "differently what your fixed function now accepts, make it consistent with your fix, even if it "
    "does not fail the way the issue describes; leave siblings that already behave the same unchanged.")


def _extension(path: str) -> str | None:
    return next((ext for ext in (*_DEFINITION, *_DEFINITION_EXTRA) if path.endswith(ext)), None)


def is_source(path: str) -> bool:
    """A changed file the check reads: Go/Python/PHP with the v63 filter, other languages with their own."""
    ext = _extension(path)
    if ext is None:
        return False
    if ext in _DEFINITION:
        return not _NOT_SOURCE.search(path)
    return not _NOT_SOURCE_EXTRA.search(path)


def parts(name: str) -> list[str]:
    return [p.lower() for chunk in name.split("_") for p in _PARTS.findall(chunk)] or [name.lower()]


def is_sibling(changed: str, other: str) -> bool:
    """Names that differ by exactly one part (getArrayNode/getMapNode) or one letter (RPUSHX/LPUSHX)."""
    if changed == other:
        return False
    a, b = parts(changed), parts(other)
    if len(a) == len(b) >= 2:
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) == len(b) == 1 and len(changed) == len(other) >= 4:
        return sum(x != y for x, y in zip(changed.lower(), other.lower())) == 1
    return False


def changed_lines(diff: str) -> dict[str, set[int]]:
    """New-side line numbers touched in each changed source file (a deletion marks the line after it)."""
    lines: dict[str, set[int]] = {}
    path, number = None, 0
    for line in diff.splitlines():
        file_match = _FILE.match(line)
        if file_match:
            path = file_match.group(2)
            path = path if is_source(path) else None
            continue
        hunk = _HUNK.match(line)
        if hunk:
            number = int(hunk.group(1))
            continue
        if path is None or line.startswith(("+++", "---")):
            continue
        if line.startswith("+"):
            lines.setdefault(path, set()).add(number)
            number += 1
        elif line.startswith("-"):
            lines.setdefault(path, set()).add(number)
        elif line.startswith(" "):
            number += 1
    return lines


def definitions(path: str, text: str) -> list[tuple[int, str]]:
    ext = _extension(path)
    if ext in _DEFINITION:  # v63 behaviour, unchanged
        pattern = _DEFINITION[ext]
        return [(index, match.group(1)) for index, line in enumerate(text.splitlines(), 1)
                if (match := pattern.match(line))]
    pattern = _DEFINITION_EXTRA[ext]
    found = []
    for index, line in enumerate(text.splitlines(), 1):
        if len(line) > _MAX_LINE_CHARS:
            continue
        match = pattern.match(line)
        name = next((group for group in match.groups() if group), None) if match else None
        if name:
            found.append((index, name))
    return found


def candidates(path: str, text: str, touched: set[int]) -> tuple[list[str], list[tuple[str, str]]]:
    """Functions enclosing the touched lines, and same-file siblings not changed themselves."""
    defined = definitions(path, text)
    changed: list[str] = []
    for number in sorted(touched):
        enclosing = [name for line, name in defined if line <= number]
        if enclosing and enclosing[-1] not in changed:
            changed.append(enclosing[-1])
    found: list[tuple[str, str]] = []
    for _, other in defined:
        if other in changed or any(other == seen for seen, _ in found):
            continue
        match = next((name for name in changed if is_sibling(name, other)), None)
        if match:
            found.append((other, match))
    return changed, found


def format_note(found: list[tuple[str, str, str]]) -> str:
    if not found:
        return INTRODUCTION
    shown = found[: SIBLING_CONFIGURATION["max_candidates"]]
    listing = "\n".join(f"- {path}: {other} (like {changed})" for path, other, changed in shown)
    more = len(found) - len(shown)
    return (INTRODUCTION + "\nFunctions defined next to your change whose names differ from a changed "
            "function by one part (found by name only, they may be unrelated):\n" + listing
            + (f"\n- ... and {more} more" if more > 0 else ""))


class SiblingCheck:
    def __init__(self, workdir: str):
        self.workdir = workdir
        self.state: dict[str, Any] = {"changed": [], "siblings": [], "errors": 0}

    async def note(self, environment, verification_state: dict[str, Any]) -> str | None:
        """Note for the checkpoint, or None when the diff has no source change; never raises."""
        try:
            diff = next((record.get("stdout") or "" for record in verification_state.get("records", [])
                         if record.get("name") == "diff"), "")
            touched = changed_lines(diff)
            if not touched:
                return None
            found: list[tuple[str, str, str]] = []
            for path in list(touched)[: SIBLING_CONFIGURATION["max_files"]]:
                result = await environment.exec(command=f"cat -- {shlex.quote(path)}", cwd=self.workdir,
                                                timeout_sec=SIBLING_CONFIGURATION["timeout_sec"])
                if result.return_code != 0:
                    continue
                text = (result.stdout or "")[: SIBLING_CONFIGURATION["max_file_chars"]]
                changed, siblings = candidates(path, text, touched[path])
                self.state["changed"].extend(f"{path}:{name}" for name in changed)
                found.extend((path, other, name) for other, name in siblings)
            self.state["siblings"] = [f"{path}:{other}" for path, other, _ in found]
            return format_note(found)
        except Exception:
            self.state["errors"] += 1
            return INTRODUCTION
