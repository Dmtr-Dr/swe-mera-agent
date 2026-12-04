"""One read-only checkpoint; never an acceptance gate or a second agent."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
import re
import shlex

VERIFY_CONFIGURATION = {"checkpoint_count": 1, "snapshot_timeout_sec": 15,
                        "display_diff_max_chars": 24000}


def bounded(text, limit):
    marker = "\n... [snapshot truncated; inspect the repository through bash for more]"
    return text if len(text) <= limit else text[:limit-len(marker)] + marker


class FinalVerification:
    def __init__(self, environment, logs_dir: Path, workdir: str):
        self.environment = environment
        self.logs_dir = logs_dir
        self.workdir = workdir
        self.base_commit: str | None = None
        self.requested = False
        self.state = {"checkpoint_count": 0, "status": "not_requested"}

    async def start(self):
        try:
            async with asyncio.timeout(5):
                result = await self.environment.exec(command="git rev-parse --verify HEAD",
                    cwd=self.workdir, timeout_sec=5)
            commit = (result.stdout or "").strip()
            if result.return_code != 0 or not re.fullmatch(r"[0-9a-fA-F]{40,64}", commit):
                raise ValueError("initial Git commit unavailable")
            self.base_commit = commit
        except Exception as exc:
            self.state["base_error"] = type(exc).__name__

    async def checkpoint(self):
        self.requested = True
        self.state.update(checkpoint_count=1, status="requested", base_commit=self.base_commit)
        records = []
        if self.base_commit:
            base = shlex.quote(self.base_commit)
            commands = [
                ("diff", f"git --no-pager diff --no-ext-diff --no-textconv {base} --"),
                ("diff_check", f"git --no-pager diff --check --no-ext-diff {base} --"),
                ("status_including_new_files", "git --no-optional-locks status --short --untracked-files=all"),
            ]
        else:
            commands = [("status_including_new_files", "git --no-optional-locks status --short --untracked-files=all")]
        try:
            async with asyncio.timeout(VERIFY_CONFIGURATION["snapshot_timeout_sec"]):
                for name, command in commands:
                    result = await self.environment.exec(command=command, cwd=self.workdir,
                        timeout_sec=15, env={"GIT_OPTIONAL_LOCKS": "0"})
                    records.append({"name": name, "command": command,
                        "return_code": result.return_code,
                        "stdout": result.stdout or "", "stderr": result.stderr or ""})
            self.state["status"] = "captured" if self.base_commit else "partial_base_unavailable"
        except Exception as exc:
            self.state.update(status="snapshot_error", error=type(exc).__name__)
        finally:
            self.state["records"] = records
            self.state["new_files"] = [line[3:] for record in records
                if record["name"] == "status_including_new_files"
                for line in record["stdout"].splitlines()
                if line.startswith("?? ") or "A" in line[:2]]
            try:
                self.logs_dir.mkdir(parents=True, exist_ok=True)
                target = self.logs_dir / "final-verification.json"
                temporary = target.with_suffix(".json.tmp")
                temporary.write_text(json.dumps(self.state, ensure_ascii=False, indent=2), encoding="utf-8")
                temporary.replace(target)
            except Exception as exc:
                self.state["log_error"] = type(exc).__name__
        sections = []
        for record in records:
            limit = 24000 if record["name"] == "diff" else 8000
            sections.append(record["name"] + f" (exit_code={record['return_code']}):\n" +
                bounded(record["stdout"] + "\nstderr:\n" + record["stderr"], limit))
        sections.append("New file names (contents not included):\n" +
            bounded("\n".join(self.state["new_files"]) or "(none observed)", 8000))
        return (
            "Submission deferred once for an optional final verification. The submit "
            "command was not executed. This is the only checkpoint; your next standalone "
            "submit command will finish without conditions.\n"
            "Recheck the original issue scenario after the latest edit, one meaningful "
            "boundary case, and compatibility of the affected behavior. You may fix the "
            "candidate before submitting again. Missing dependencies are limitations; "
            "checks you could not run must not be claimed as successful. No green-check "
            "requirement is imposed.\n"
            "Read-only snapshot relative to the initial commit (untracked/new file names "
            "are in status; read their contents with bash if needed). Snapshot status: "
            + self.state["status"] + ".\n" + "\n\n".join(sections)
        )
