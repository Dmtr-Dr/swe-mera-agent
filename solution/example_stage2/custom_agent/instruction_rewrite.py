"""Replace the task template's 8-phase methodology with a short workflow (v53).

The SWE-MERA task instruction asks for 8 phases (reading, running the tests,
exploration, a reproduction script "before implementing any fix", fix analysis,
then implementation) and says "be thorough in your exploration". In the
stage-1 sweep 46 of 71 failed v44 attempts never edited a source file: the
agent found the right file within a few steps but stayed in phases 1-3 until
the step limit. The template also states that all dependencies are installed,
which is false for every PHP task (no vendor/). This rewrite keeps the issue,
the constraints and the submission rules verbatim and replaces only the
methodology block and that sentence. Without the expected markers the
instruction is returned unchanged.
"""
from __future__ import annotations

import re

_PHASES_START = "Follow these phases to resolve the issue:"
_PHASES_END = "IMPORTANT CONSTRAINTS:"
_ENVIRONMENT = re.compile(r"Also the development \w+ environment is already set up for you "
                          r"\(i\.e\., all dependencies already installed\), so you don't need to install "
                          r"other packages\.")

ENVIRONMENT_LINE = ("Do not spend steps installing packages or setting up the environment: some "
                    "dependencies may be missing here and network access may be blocked. The project's "
                    "own test setup is applied when your change is evaluated.")


def workflow(max_steps: int) -> str:
    return (
        f"How to work (you have at most {max_steps} tool calls, so keep exploration short):\n"
        "1. Read the issue and locate the code responsible for it (grep, sed -n, cat).\n"
        "2. As soon as you know where the problem is, edit the source to fix it. Make the first "
        "fix early; you can refine it afterwards.\n"
        "3. Check the fix: run the relevant existing tests if they can run here, otherwise a small "
        "script. Also check the other cases the issue mentions.\n"
        "4. Review `git diff`, remove helper files you created, then submit."
    )


def rewrite_instruction(instruction: str, max_steps: int, workflow_text: str | None = None) -> tuple[str, bool]:
    """(instruction for the model, whether it was rewritten); never raises.

    `workflow_text` replaces the default `workflow(max_steps)` block (v57 budget wording).
    """
    try:
        start = instruction.find(_PHASES_START)
        end = instruction.find(_PHASES_END)
        if start < 0 or end <= start:
            return instruction, False
        text = instruction[:start] + (workflow_text or workflow(max_steps)) + "\n\n" + instruction[end:]
        text = _ENVIRONMENT.sub(ENVIRONMENT_LINE, text)
        return text, True
    except Exception:
        return instruction, False
