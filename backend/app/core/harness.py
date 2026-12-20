"""Execution harness primitives: budgets, cancellation, pause, bounded retries."""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Awaitable, Callable, TypeVar

T = TypeVar("T")


class RunCancelled(Exception):
    """User cancelled the run."""


class BudgetExceeded(Exception):
    """A run-level execution budget was exhausted."""


@dataclass
class RunBudget:
    max_llm_calls: int
    max_tool_calls: int
    max_seconds: float
    llm_calls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    started: float = field(default_factory=time.time)

    def snapshot(self) -> dict:
        return {"llm_calls": self.llm_calls, "tool_calls": self.tool_calls,
                "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cost_usd": round(self.cost_usd, 6), "elapsed_s": round(time.time() - self.started, 1),
                "limits": {"llm_calls": self.max_llm_calls, "tool_calls": self.max_tool_calls,
                           "seconds": self.max_seconds}}


class RunControl:
    """Cooperative cancellation + pause, checked at every agent/tool boundary."""

    def __init__(self, budget: RunBudget):
        self.budget = budget
        self.cancelled = False
        self._resume = asyncio.Event()
        self._resume.set()

    @property
    def paused(self) -> bool:
        return not self._resume.is_set()

    def pause(self) -> None:
        self._resume.clear()

    def resume(self) -> None:
        self._resume.set()

    def cancel(self) -> None:
        self.cancelled = True
        self._resume.set()

    async def checkpoint(self, *, llm: bool = False, tool: bool = False) -> None:
        """Block while paused; raise if cancelled or over budget. Counts usage."""
        await self._resume.wait()
        if self.cancelled:
            raise RunCancelled("Run cancelled by user")
        b = self.budget
        if time.time() - b.started > b.max_seconds:
            raise BudgetExceeded(f"Run exceeded {b.max_seconds:.0f}s time budget")
        if llm:
            if b.llm_calls >= b.max_llm_calls:
                raise BudgetExceeded(f"LLM call budget exhausted ({b.max_llm_calls})")
            b.llm_calls += 1
        if tool:
            if b.tool_calls >= b.max_tool_calls:
                raise BudgetExceeded(f"Tool call budget exhausted ({b.max_tool_calls})")
            b.tool_calls += 1


async def with_retries(fn: Callable[[], Awaitable[T]], *, retries: int, timeout_s: float,
                       retry_on: tuple[type[BaseException], ...],
                       on_retry: Callable[[int, BaseException], Awaitable[None]] | None = None) -> T:
    """Run `fn` with a timeout and bounded exponential-backoff retries."""
    attempt = 0
    while True:
        try:
            return await asyncio.wait_for(fn(), timeout=timeout_s)
        except retry_on as exc:
            if attempt >= retries:
                raise
            attempt += 1
            if on_retry:
                await on_retry(attempt, exc)
            await asyncio.sleep(min(0.5 * 2 ** attempt, 4))
