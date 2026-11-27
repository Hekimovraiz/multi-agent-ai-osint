"""Araşdırma büdcəsi: LLM sorğuları, alət çağırışları, vaxt."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from .config import Budget


class BudgetExceeded(Exception):
    pass


@dataclass
class RunBudget:
    limits: Budget
    llm_calls: int = 0
    tool_calls: int = 0
    started: float = field(default_factory=time.monotonic)

    def elapsed_minutes(self) -> float:
        return (time.monotonic() - self.started) / 60

    def time_left(self) -> bool:
        return self.elapsed_minutes() < self.limits.max_minutes

    def charge_llm(self) -> None:
        if self.llm_calls >= self.limits.max_llm_calls:
            raise BudgetExceeded("LLM sorğu limiti doldu")
        if not self.time_left():
            raise BudgetExceeded("vaxt limiti doldu")
        self.llm_calls += 1

    def charge_tool(self) -> None:
        if self.tool_calls >= self.limits.max_tool_calls:
            raise BudgetExceeded("alət çağırışı limiti doldu")
        if not self.time_left():
            raise BudgetExceeded("vaxt limiti doldu")
        self.tool_calls += 1

    def exhausted(self) -> bool:
        return (
            self.llm_calls >= self.limits.max_llm_calls
            or self.tool_calls >= self.limits.max_tool_calls
            or not self.time_left()
        )

    def summary(self) -> dict:
        return {
            "llm_calls": self.llm_calls,
            "tool_calls": self.tool_calls,
            "minutes": round(self.elapsed_minutes(), 2),
        }
