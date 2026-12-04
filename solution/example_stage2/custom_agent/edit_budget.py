"""Edit budget: a status line on every step (v57) and a forced first edit (v58).

In the stage-1 hard pool v53 opened the right file by step ~4 and named the
cause by step ~13 (75th percentile 23-30), yet 15 of 28 attempts never edited
a source file. The v54 reminder (one note inside a tool result at step 40)
was ignored: it came once, read as command output, and left the 12-step
history window soon after.

- BudgetStatus (v57): after every command one line shows calls used, which
  source files differ from the checkout, and the plan (locate by call 20,
  edit by call 25), so the budget is always in the latest message.
- ForceEdit (v58): from call 25, while no source file has changed, a separate
  user message asks for the edit as the next command, quoting the agent's
  latest diagnosis; at most two such messages.

Both only read `git status`; nothing is skipped or blocked, and a failed
check never raises into the agent loop.
"""
from __future__ import annotations

from typing import Any

from .edit_nudge import _NOT_SOURCE, _changed_paths, _latest_diagnosis

BUDGET_CONFIGURATION = {"locate_by": 20, "edit_by": 25, "max_force_prompts": 2, "status_timeout_sec": 10,
                        "listed_files": 3}


def budget_workflow(max_steps: int) -> str:
    """The v53 workflow with numbers; replaces it in the rewritten instruction (v57)."""
    locate, edit = BUDGET_CONFIGURATION["locate_by"], BUDGET_CONFIGURATION["edit_by"]
    return (
        f"How to work ({max_steps} tool calls in total; a status line after each command shows how many "
        "you have used):\n"
        f"1. Calls 1-{locate}: read the issue and locate the code responsible for it (grep, sed -n, cat). "
        "Do not install packages or try to run the whole test suite.\n"
        f"2. By call {edit} edit the source with your best fix, even if you are not fully sure. Edits are "
        "cheap: `git diff` shows them and `git checkout -- FILE` undoes them.\n"
        "3. If the issue lists several cases, places or settings, cover each of them.\n"
        "4. Then check the fix: run the relevant existing tests if they can run here, otherwise a small "
        "script; correct what fails.\n"
        "5. Review `git diff`, remove helper files you created, then submit."
    )


async def source_changes(environment, workdir: str) -> list[str] | None:
    """Changed non-test, non-helper paths, or None when git status cannot be read."""
    result = await environment.exec(
        command="git --no-optional-locks status --porcelain --untracked-files=all",
        cwd=workdir, timeout_sec=BUDGET_CONFIGURATION["status_timeout_sec"],
        env={"GIT_OPTIONAL_LOCKS": "0"})
    if result.return_code != 0:
        return None
    return [p for p in _changed_paths(result.stdout or "") if not _NOT_SOURCE.search(p)]


class BudgetStatus:
    def __init__(self, workdir: str, max_steps: int):
        self.workdir = workdir
        self.max_steps = max_steps
        self.state: dict[str, Any] = {"lines": 0, "errors": 0, "first_source_change": None}

    async def line(self, environment, step: int) -> str:
        """One status line for this step; never raises."""
        try:
            paths = await source_changes(environment, self.workdir)
        except Exception:
            paths = None
        self.state["lines"] += 1
        if paths is None:
            self.state["errors"] += 1
            changed = "unknown"
        elif paths:
            shown = BUDGET_CONFIGURATION["listed_files"]
            changed = ", ".join(paths[:shown]) + (f" (+{len(paths) - shown} more)" if len(paths) > shown else "")
            if self.state["first_source_change"] is None:
                self.state["first_source_change"] = step
        else:
            changed = "none"
        if paths:
            plan = "next: check the change, cover every case in the issue, then submit"
        else:
            plan = (f"plan: locate by call {BUDGET_CONFIGURATION['locate_by']}, edit the source by call "
                    f"{BUDGET_CONFIGURATION['edit_by']}, then check")
        return f"[call {step}/{self.max_steps} · source files changed: {changed} · {plan}]"


class ForceEdit:
    def __init__(self, workdir: str, max_steps: int):
        self.workdir = workdir
        self.max_steps = max_steps
        self.state: dict[str, Any] = {"prompts": [], "edited_at": None, "errors": 0}

    async def check(self, environment, step: int, messages: list[dict[str, Any]]) -> str | None:
        """Text of a user message demanding the edit now, or None; never raises."""
        if (step < BUDGET_CONFIGURATION["edit_by"] or self.state["edited_at"] is not None
                or len(self.state["prompts"]) >= BUDGET_CONFIGURATION["max_force_prompts"]):
            return None
        try:
            paths = await source_changes(environment, self.workdir)
        except Exception:
            paths = None
        if paths is None:
            self.state["errors"] += 1
            return None
        if paths:
            self.state["edited_at"] = step
            return None
        self.state["prompts"].append(step)
        text = (f"Exploration budget used ({step} of {self.max_steps} calls) and no source file has been "
                "changed yet.\nYour NEXT command must edit the source file you believe is responsible, applying "
                "your best current fix (sed -i, python - <<'EOF', or cat > FILE). Do not read more files first. "
                "You can refine or revert the change afterwards (`git diff`, `git checkout -- FILE`); "
                f"{self.max_steps - step} calls remain for checking it.")
        diagnosis = _latest_diagnosis(messages)
        if diagnosis:
            text += f'\nYour latest diagnosis (step {diagnosis[0]}): "{diagnosis[1]}"'
        return text
