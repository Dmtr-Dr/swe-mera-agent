"""Per-request thinking control for Qwen3.8 (v42-v44).

The vLLM server keeps v9's default ``enable_thinking=false``; a thinking request
adds ``chat_template_kwargs`` plus Qwen's thinking sampling, which vLLM applies
on top of the server defaults. Non-thinking requests are byte-identical to v9.

Modes:
  all  - think on every step until ``deadline_sec`` of agent wall time;
  plan - think on the first ``plan_steps`` steps, on the step after the first
         submit checkpoint, and once after ``stall_steps`` steps without any
         repository change; otherwise behave exactly like v9.
A thinking response cut by ``finish_reason=length`` without a tool call makes
the next request non-thinking, so the agent cannot loop on truncated reasoning.
"""
from __future__ import annotations

import asyncio
import hashlib
import time

THINKING_CONFIG = {
    "mode": "all",
    "temperature": 1.0,
    "max_tokens": 16384,
    "deadline_sec": 1200,
    "plan_steps": 6,
    "stall_steps": 15,
    "keep_reasoning_steps": 2,  # used only after a context overflow (v82)
    "preserve_thinking": True,
}

FINGERPRINT_COMMAND = ("git --no-optional-locks status --porcelain --untracked-files=all; "
                       "git --no-optional-locks diff HEAD")


def thinking_sampling() -> dict:
    """Qwen3.8 model-card thinking sampling (T=1.0, top_p 0.95, top_k 20); repetition_penalty 1.0 overrides v9's 1.05."""
    return {"temperature": THINKING_CONFIG["temperature"], "top_p": 0.95, "top_k": 20, "repetition_penalty": 1.0}


class ThinkingPolicy:
    def __init__(self, environment, workdir: str, clock=time.monotonic):
        self.environment = environment
        self.workdir = workdir
        self.clock = clock
        self.started = clock()
        self.mode = THINKING_CONFIG["mode"]
        self.current = False
        self.pending_reason: str | None = None
        self.suppress_next = False
        self.was_requested = False
        self.fingerprint: str | None = None
        self.steps_since_change = 0
        self.last_decision: dict = {}
        self.stats = {"thinking_steps": 0, "plain_steps": 0, "truncated": 0}

    def decide(self, step_number: int) -> dict:
        elapsed = self.clock() - self.started
        reason = None
        blocked = None
        if elapsed >= THINKING_CONFIG["deadline_sec"]:
            blocked = "deadline"
        elif self.suppress_next:
            blocked = "after_truncation"
        elif self.mode == "all":
            reason = "all"
        elif step_number <= THINKING_CONFIG["plan_steps"]:
            reason = "plan"
        elif self.pending_reason:
            reason = self.pending_reason
        self.suppress_next = False
        if reason:
            self.pending_reason = None
        self.current = reason is not None
        self.stats["thinking_steps" if self.current else "plain_steps"] += 1
        self.last_decision = {"enabled": self.current, "reason": reason or blocked or "off",
                              "elapsed_sec": round(elapsed, 1)}
        return self.last_decision

    def request_overrides(self) -> dict:
        if not self.current:
            return {}
        return {**thinking_sampling(), "max_tokens": THINKING_CONFIG["max_tokens"],
                "chat_template_kwargs": {"enable_thinking": True,
                                         "preserve_thinking": THINKING_CONFIG["preserve_thinking"]}}

    def after_response(self, finish_reason: str | None, has_tool_call: bool) -> None:
        if self.current and finish_reason == "length" and not has_tool_call:
            self.suppress_next = True
            self.stats["truncated"] += 1

    async def after_step(self, verification_requested: bool) -> None:
        if self.mode != "plan":
            return
        if verification_requested and not self.was_requested:
            self.pending_reason = "checkpoint"
        self.was_requested = verification_requested
        fingerprint = await self._fingerprint()
        if fingerprint is None:
            return
        if fingerprint != self.fingerprint:
            self.fingerprint = fingerprint
            self.steps_since_change = 0
            return
        self.steps_since_change += 1
        if self.steps_since_change >= THINKING_CONFIG["stall_steps"]:
            self.pending_reason = self.pending_reason or "stalled"
            self.steps_since_change = 0

    async def _fingerprint(self) -> str | None:
        try:
            async with asyncio.timeout(15):
                result = await self.environment.exec(command=FINGERPRINT_COMMAND, cwd=self.workdir, timeout_sec=10)
        except asyncio.CancelledError:
            raise
        except Exception:
            return None
        if result.return_code != 0:
            return None
        return hashlib.sha256((result.stdout or "").encode("utf-8", "replace")).hexdigest()

    def configuration(self) -> dict:
        return {**THINKING_CONFIG, "thinking_sampling": thinking_sampling()}
