"""Alət ("süpürgə") infrastrukturu.

AI modelləri internetə özü girə bilmir. Agent hansı aləti hansı
arqumentlə çağıracağına qərar verir, alət isə real sorğunu icra edir.

ToolBox:
  - keş: eyni alət + eyni arqument iki dəfə xarici sorğuya getmir
  - visited: başqa agentin artıq etdiyi axtarış haqqında agentə xəbər verir
  - limitlər: hər alət üçün eyni anda sorğu sayı və minimum interval
  - büdcə: ümumi alət çağırışı limitini sayır
"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from ..budget import RunBudget
from ..textutil import stable_hash, truncate


@dataclass
class ToolResult:
    text: str
    urls: list[str] = field(default_factory=list)          # bu nəticədə görünən mənbə URL-ləri
    titles: dict[str, str] = field(default_factory=dict)
    page_texts: dict[str, str] = field(default_factory=dict)  # url -> tam mətn (sitat yoxlaması üçün)
    ok: bool = True

    def to_cache(self) -> dict:
        return {"text": self.text, "urls": self.urls, "titles": self.titles, "page_texts": self.page_texts, "ok": self.ok}

    @classmethod
    def from_cache(cls, d: dict) -> "ToolResult":
        return cls(**d)


ToolFn = Callable[..., Awaitable[ToolResult]]


@dataclass
class Tool:
    name: str
    description: str
    params: dict[str, str]
    fn: ToolFn
    concurrency: int = 4
    min_interval: float = 0.0
    visit_kind: str = ""            # "query" və ya "url": təkrar yoxlaması üçün
    visit_arg: str = ""
    cacheable: bool = True
    _sem: asyncio.Semaphore | None = None
    _last: float = 0.0
    _lock: asyncio.Lock | None = None

    def signature(self) -> str:
        args = ", ".join(f'"{k}": {v}' for k, v in self.params.items())
        return f"- {self.name}: {self.description}\n  args: {{{args}}}"


class ToolBox:
    def __init__(self, kb=None, budget: RunBudget | None = None, ttl_hours: float = 12.0, max_chars: int = 5000):
        self.tools: dict[str, Tool] = {}
        self.kb = kb
        self.budget = budget
        self.ttl_hours = ttl_hours
        self.max_chars = max_chars
        self.stats: dict[str, dict[str, int]] = {}

    def register(self, tool: Tool) -> None:
        self.tools[tool.name] = tool

    def describe(self, names: list[str] | None = None) -> str:
        items = [t for n, t in self.tools.items() if not names or n in names]
        return "\n".join(t.signature() for t in items)

    async def call(self, name: str, args: dict[str, Any], run_id: int | None = None, actor: str = "") -> tuple[ToolResult, str]:
        """Aləti çağırır. Qaytarır: (nəticə, qeyd). Qeyd agentə əlavə məlumat verir (məs. təkrar)."""
        tool = self.tools.get(name)
        if tool is None:
            return ToolResult(f"Naməlum alət: {name}. Mövcud: {', '.join(self.tools)}", ok=False), ""
        args = {k: v for k, v in (args or {}).items() if k in tool.params}
        missing = [k for k in tool.params if k not in args and "optional" not in tool.params[k]]
        if missing:
            return ToolResult(f"{name}: çatışmayan arqument(lər): {missing}", ok=False), ""

        st = self.stats.setdefault(name, {"calls": 0, "cache_hits": 0, "errors": 0})
        note = ""
        if tool.visit_kind and self.kb is not None and run_id is not None:
            key = str(args.get(tool.visit_arg, "")).strip().lower()
            if key and not self.kb.mark_visited(run_id, tool.visit_kind, f"{name}:{key}", actor):
                note = "QEYD: bu sorğunu başqa agent artıq edib; nəticə keşdən verilir. Fərqli bucaq sınayın."

        cache_key = "tool:" + stable_hash({"n": name, "a": args})
        if tool.cacheable and self.kb is not None:
            hit = self.kb.cache_get(cache_key)
            if hit:
                st["cache_hits"] += 1
                return ToolResult.from_cache(hit), note

        if self.budget:
            self.budget.charge_tool()
        if tool._sem is None:
            tool._sem = asyncio.Semaphore(tool.concurrency)
            tool._lock = asyncio.Lock()
        async with tool._sem:
            if tool.min_interval:
                async with tool._lock:
                    wait = tool._last + tool.min_interval - time.monotonic()
                    if wait > 0:
                        await asyncio.sleep(wait)
                    tool._last = time.monotonic()
            st["calls"] += 1
            try:
                result = await tool.fn(**args)
            except Exception as e:  # alət xətası agenti dayandırmamalıdır
                st["errors"] += 1
                return ToolResult(f"{name} xətası: {type(e).__name__}: {e}", ok=False), note

        result.text = truncate(result.text, self.max_chars)
        if tool.cacheable and self.kb is not None and result.ok:
            self.kb.cache_put(cache_key, result.to_cache(), self.ttl_hours)
        if not result.ok:
            st["errors"] += 1
        return result, note
