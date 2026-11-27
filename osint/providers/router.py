"""Model Router: hansı tapşırığa hansı modeli verəcəyini seçir və xətada avtomatik başqasına keçir.

Hər model üçün "slot" saxlanılır: limit sayğacları, soyuma vaxtı (cooldown),
ardıcıl xətalar, statistika. Seçim qaydası:

  1. Rol üçün uyğun səviyyə (tier): koordinator/analitik → güclü, işçi → orta/yüngül
  2. Həssas data varsa, datanı öyrənmə üçün saxlayan provayderlər çıxarılır
  3. Limitə dirənmiş, soyuyan və ya söndürülmüş modellər çıxarılır
  4. Qalanlar arasında yük bərabər paylanır (ən az istifadə olunan əvvəl)

Xəta olanda:
  429           → model soyumağa göndərilir (Retry-After və ya eksponensial), növbəti modelə keçilir
  401/403/404   → model bu run üçün söndürülür
  5xx/timeout   → qısa soyuma, növbəti modelə keçilir
  400 + json    → eyni model JSON rejimi olmadan bir daha sınanır
"""
from __future__ import annotations

import asyncio
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date
from typing import Callable

from ..budget import BudgetExceeded, RunBudget
from ..textutil import stable_hash
from .base import (
    AuthError,
    BadRequestError,
    ChatRequest,
    ChatResponse,
    ModelNotFoundError,
    ModelSpec,
    Provider,
    ProviderError,
    RateLimitError,
)

ROLE_TIERS: dict[str, list[int]] = {
    "gate": [2, 1, 3],
    "coordinator": [1, 2, 3],
    "worker": [2, 3, 1],
    "verifier": [2, 1, 3],
    "analyst": [1, 2, 3],
}


class NoModelAvailable(Exception):
    pass


@dataclass
class Slot:
    spec: ModelSpec
    provider: Provider
    cooldown_until: float = 0.0
    failures: int = 0
    disabled: str = ""
    json_ok: bool = True
    recent: deque = field(default_factory=deque)
    day: date = field(default_factory=date.today)
    day_count: int = 0
    in_flight: int = 0
    last_used: float = 0.0
    calls: int = 0
    errors: int = 0
    tokens: int = 0
    latency_total: float = 0.0

    @property
    def id(self) -> str:
        return self.spec.id

    def _roll(self, now: float) -> None:
        while self.recent and now - self.recent[0] > 60:
            self.recent.popleft()
        if self.day != date.today():
            self.day, self.day_count = date.today(), 0

    def available(self, now: float) -> bool:
        self._roll(now)
        if self.disabled:
            return False
        if now < self.cooldown_until:
            return False
        if len(self.recent) >= self.spec.rpm:
            return False
        if self.day_count >= self.spec.rpd:
            return False
        if self.in_flight >= self.spec.max_concurrent:
            return False
        return True

    def next_ready(self, now: float) -> float:
        if self.disabled or self.day_count >= self.spec.rpd:
            return float("inf")
        t = max(now, self.cooldown_until)
        if len(self.recent) >= self.spec.rpm and self.recent:
            t = max(t, self.recent[0] + 60)
        return t

    def status(self) -> dict:
        avg = self.latency_total / self.calls if self.calls else 0
        return {
            "model": self.id,
            "tier": self.spec.tier,
            "calls": self.calls,
            "errors": self.errors,
            "tokens": self.tokens,
            "avg_latency": round(avg, 2),
            "disabled": self.disabled,
            "cooling": max(0.0, round(self.cooldown_until - time.monotonic(), 1)),
        }


LogFn = Callable[[str, str, object], None]


class ModelRouter:
    def __init__(
        self,
        providers: dict[str, Provider],
        budget: RunBudget | None = None,
        cache=None,
        cache_ttl_hours: float = 24.0,
        log: LogFn | None = None,
        max_wait: float = 90.0,
    ):
        self.slots: list[Slot] = []
        for prov in providers.values():
            for m in prov.spec.models:
                self.slots.append(Slot(spec=m, provider=prov))
        self.budget = budget
        self.cache = cache
        self.cache_ttl_hours = cache_ttl_hours
        self.log = log or (lambda actor, kind, detail: None)
        self.max_wait = max_wait

    # ---------------------------------------------------------------- select
    def candidates(self, role: str, sensitive: bool = False, avoid_providers: set[str] | None = None, exclude: set[str] | None = None) -> list[Slot]:
        now = time.monotonic()
        tiers = ROLE_TIERS.get(role, [1, 2, 3])
        avoid_providers = avoid_providers or set()
        exclude = exclude or set()
        pool = []
        for s in self.slots:
            if s.id in exclude or not s.available(now):
                continue
            if sensitive and s.spec.trains_on_data:
                continue
            if s.spec.roles and role not in s.spec.roles:
                continue
            if s.spec.tier not in tiers:
                continue
            pool.append(s)

        def key(s: Slot):
            tier_rank = tiers.index(s.spec.tier)
            avoid = 1 if s.spec.provider in avoid_providers else 0
            load = s.in_flight / max(1, s.spec.max_concurrent) + len(s.recent) / max(1, s.spec.rpm)
            return (tier_rank, avoid, round(load, 1), s.last_used)

        return sorted(pool, key=key)

    def usable_count(self, sensitive: bool = False) -> int:
        return sum(1 for s in self.slots if not s.disabled and not (sensitive and s.spec.trains_on_data))

    # -------------------------------------------------------------- complete
    async def complete(
        self,
        role: str,
        messages: list[dict[str, str]],
        *,
        json: bool = False,
        sensitive: bool = False,
        max_tokens: int = 2048,
        temperature: float | None = None,
        avoid_providers: set[str] | None = None,
        use_cache: bool = True,
        max_attempts: int = 10,
    ) -> ChatResponse:
        cache_key = "llm:" + stable_hash({"m": messages, "j": json, "r": role}) if (self.cache and use_cache) else None
        if cache_key:
            hit = self.cache.cache_get(cache_key)
            if hit:
                return ChatResponse(text=hit["text"], model_id=hit["model_id"] + " (cache)")

        tried: set[str] = set()
        last_error: Exception | None = None
        deadline = time.monotonic() + self.max_wait
        attempts = 0
        while attempts < max_attempts:
            pool = self.candidates(role, sensitive, avoid_providers, exclude=tried)
            if not pool:
                if tried and not self.candidates(role, sensitive, avoid_providers):
                    tried.clear()  # hamısı sınanıb; soyuyanları gözləyək
                wait = self._time_until_ready(role, sensitive)
                if wait == float("inf") or time.monotonic() + wait > deadline:
                    break
                await asyncio.sleep(max(0.05, min(wait, 10)))
                tried.clear()
                continue

            slot = pool[0]
            tried.add(slot.id)
            attempts += 1
            if self.budget:
                self.budget.charge_llm()  # BudgetExceeded yuxarı ötürülür
            use_json = json and slot.json_ok
            try:
                resp = await self._call(slot, messages, use_json, max_tokens, temperature)
            except BadRequestError as e:
                last_error = e
                if use_json:
                    slot.json_ok = False
                    tried.discard(slot.id)
                    self.log("router", "json_off", slot.id)
                    continue
                self._penalize(slot, e, cooldown=30)
                continue
            except RateLimitError as e:
                last_error = e
                cd = e.retry_after if e.retry_after else min(120.0, 8.0 * (2 ** slot.failures))
                self._penalize(slot, e, cooldown=cd)
                continue
            except (AuthError, ModelNotFoundError) as e:
                last_error = e
                slot.disabled = str(e)[:200]
                slot.errors += 1
                self.log("router", "disabled", {"model": slot.id, "error": str(e)[:200]})
                continue
            except ProviderError as e:
                last_error = e
                self._penalize(slot, e, cooldown=min(60.0, 3.0 * (2 ** slot.failures)))
                continue

            if cache_key:
                self.cache.cache_put(cache_key, {"text": resp.text, "model_id": resp.model_id}, self.cache_ttl_hours)
            return resp

        raise NoModelAvailable(f"'{role}' rolu üçün işlək model qalmadı. Son xəta: {last_error}")

    async def _call(self, slot: Slot, messages, use_json: bool, max_tokens: int, temperature: float | None) -> ChatResponse:
        now = time.monotonic()
        slot.recent.append(now)
        slot.day_count += 1
        slot.in_flight += 1
        slot.last_used = now
        slot.calls += 1
        try:
            req = ChatRequest(
                messages=messages,
                temperature=slot.spec.temperature if temperature is None else temperature,
                max_tokens=max_tokens,
                json=use_json,
            )
            resp = await slot.provider.chat(slot.spec, req)
        finally:
            slot.in_flight -= 1
        slot.failures = 0
        slot.tokens += resp.prompt_tokens + resp.completion_tokens
        slot.latency_total += resp.latency
        return resp

    def _penalize(self, slot: Slot, err: Exception, cooldown: float) -> None:
        slot.failures += 1
        slot.errors += 1
        slot.cooldown_until = time.monotonic() + cooldown
        self.log("router", "fallback", {"model": slot.id, "cooldown": round(cooldown, 1), "error": str(err)[:160]})

    def _time_until_ready(self, role: str, sensitive: bool) -> float:
        now = time.monotonic()
        tiers = ROLE_TIERS.get(role, [1, 2, 3])
        times = [
            s.next_ready(now) - now
            for s in self.slots
            if s.spec.tier in tiers and not (sensitive and s.spec.trains_on_data) and (not s.spec.roles or role in s.spec.roles)
        ]
        return min(times) if times else float("inf")

    def status(self) -> list[dict]:
        return [s.status() for s in self.slots]


__all__ = ["ModelRouter", "NoModelAvailable", "BudgetExceeded", "ROLE_TIERS"]
