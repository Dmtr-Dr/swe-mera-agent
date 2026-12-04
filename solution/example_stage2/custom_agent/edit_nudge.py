"""One factual reminder when no source file has changed by the edit deadline (v54).

In the stage-1 sweep 46 of 71 failed v44 attempts never edited a source file,
although the agent named the cause around step 12 and then kept reading until
the step limit. At the deadline the harness checks `git status` once. If only
the agent's own helper files changed, the tool result of that step gets one
note that quotes the agent's latest diagnosis back to it. Nothing is skipped
or blocked, and the check never raises into the agent loop.
"""
from __future__ import annotations

import re
from typing import Any

NUDGE_CONFIGURATION = {"deadline_step": 40, "quote_chars": 320, "status_timeout_sec": 10}

_DIAGNOSIS = re.compile(
    r"(the (root cause|issue|problem|bug) is|now i (understand|see|found)|i (found|see|understand) the "
    r"(issue|problem|bug|root cause)|i need to (modify|change|fix|update|add)|the fix (is|should|would)|"
    r"let me (fix|implement|modify))", re.I)
_NOT_SOURCE = re.compile(r"(^|/)(tests?|testing|spec|__tests__)/|_test\.go$|(^|/)test_[^/]*\.py$|_test\.py$|"
                         r"Test\.php$|\.(md|rst|txt|diff|patch|orig|rej|bak|pdf|log)$|"
                         r"(^|/)(debug|repro|reproduce|scratch|simple_test|quick_test|tmp_|temp_)[^/]*$")


def _changed_paths(status: str) -> list[str]:
    paths = []
    for line in status.splitlines():
        if len(line) > 3:
            paths.append(line[3:].strip().strip('"').split(" -> ")[-1])
    return paths


def _latest_diagnosis(messages: list[dict[str, Any]]) -> tuple[int, str] | None:
    step = 0
    found = None
    for message in messages:
        if message.get("role") != "assistant":
            continue
        step += 1
        content = str(message.get("content") or "")
        if _DIAGNOSIS.search(content):
            found = (step, content)
    if found is None:
        return None
    text = " ".join(found[1].split())
    limit = NUDGE_CONFIGURATION["quote_chars"]
    return found[0], (text if len(text) <= limit else text[: limit - 3] + "...")


class EditNudge:
    def __init__(self, workdir: str, max_steps: int):
        self.workdir = workdir
        self.max_steps = max_steps
        self.state: dict[str, Any] = {"checked_at": None, "triggered": False, "error": None}

    async def check(self, environment, step: int, messages: list[dict[str, Any]]) -> str | None:
        """The note to append to this step's tool result, or None; runs its git check only once."""
        if self.state["checked_at"] is not None or step < NUDGE_CONFIGURATION["deadline_step"]:
            return None
        self.state["checked_at"] = step
        try:
            result = await environment.exec(
                command="git --no-optional-locks status --porcelain --untracked-files=all",
                cwd=self.workdir, timeout_sec=NUDGE_CONFIGURATION["status_timeout_sec"],
                env={"GIT_OPTIONAL_LOCKS": "0"})
            if result.return_code != 0:
                self.state["error"] = "git status failed"
                return None
            paths = _changed_paths(result.stdout or "")
            if any(not _NOT_SOURCE.search(p) for p in paths):
                return None
            self.state["triggered"] = True
            left = self.max_steps - step
            note = (f"Harness note (step {step} of {self.max_steps}): no source file has been changed yet"
                    + (f"; only {len(paths)} helper/test file(s) differ from the original checkout." if paths
                       else "; the repository is unchanged."))
            diagnosis = _latest_diagnosis(messages)
            if diagnosis:
                note += f'\nAt step {diagnosis[0]} you wrote: "{diagnosis[1]}"'
                note += ("\nIf that diagnosis still holds, edit the source now and refine it afterwards; "
                         f"{left} tool calls remain for checking and correcting the change.")
            else:
                note += (f"\nMake your best fix in the source now based on what you have found; {left} tool "
                         "calls remain for checking and correcting it.")
            return note
        except Exception as exc:
            self.state["error"] = type(exc).__name__
            return None
