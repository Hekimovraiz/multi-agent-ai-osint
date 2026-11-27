"""Orkestrator: bütün komandanı idarə edən əsas dövr.

Axın:
  1. Qapı         - mövzunun tipi, icazə, dillər
  2. Plan         - koordinator evi otaqlara bölür → tapşırıqlar lövhəsi
  3. İş dövrü     - N işçi paralel olaraq lövhədən tapşırıq götürür;
                    hər işçi tapdığını KB-yə yazır və yeni izlər təklif edir;
                    koordinator izləri süzür → lövhəyə yeni tapşırıqlar
  4. Dayanma      - büdcə, dərinlik, tapşırıq limiti, otağın doyması
  5. Yoxlama      - faktlar fərqli provayderin modelinə yoxlatdırılır
  6. Hesabat      - analitik mənbəli yekun hesabat yazır
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .agents.analyst import write_report
from .agents.base import Context
from .agents.coordinator import Lead, plan_rooms, triage_leads
from .agents.gate import run_gate
from .agents.verifier import verify_facts
from .agents.worker import WorkerOutcome, run_worker
from .budget import BudgetExceeded, RunBudget
from .config import Settings
from .kb.store import KnowledgeBase
from .providers.base import Provider
from .providers.router import ModelRouter, NoModelAvailable
from .tools import build_toolbox

TRIAGE_BATCH = 4


@dataclass
class RunResult:
    run_id: int
    status: str
    report_path: Path | None = None
    message: str = ""
    stats: dict[str, Any] = field(default_factory=dict)


class Orchestrator:
    def __init__(
        self,
        settings: Settings,
        providers: dict[str, Provider],
        kb: KnowledgeBase,
        *,
        sensitive: bool = False,
        on_event: Callable[[str, str, Any], None] | None = None,
        toolbox_factory: Callable[..., Any] | None = None,
    ):
        self.settings = settings
        self.providers = providers
        self.kb = kb
        self.sensitive = sensitive
        self.on_event = on_event
        self.toolbox_factory = toolbox_factory or build_toolbox

    async def research(self, topic: str) -> RunResult:
        if not self.providers:
            raise ValueError("Heç bir AI provayderi aktiv deyil. .env faylına ən azı bir API açarı əlavə edin.")
        s = self.settings
        budget = RunBudget(s.budget)
        run_id = self.kb.create_run(topic, {"mode": s.mode, "sensitive": self.sensitive})
        router = ModelRouter(
            self.providers, budget, cache=self.kb, cache_ttl_hours=s.llm_cache_ttl_hours,
            log=lambda a, k, d: self._emit(run_id, a, k, d),
        )
        toolbox = self.toolbox_factory(kb=self.kb, budget=budget, ttl_hours=s.tool_cache_ttl_hours, max_chars=s.observation_max_chars)
        self._emit(run_id, "orchestrator", "run_started", run_id)
        ctx = Context(self.kb, router, toolbox, s, run_id, topic, sensitive=self.sensitive, on_event=self.on_event)

        if self.sensitive and router.usable_count(sensitive=True) == 0:
            self.kb.finish_run(run_id, "failed")
            return RunResult(run_id, "failed", message="--sensitive rejimi üçün datanı saxlamayan (trains_on_data: false) heç bir model aktiv deyil.")

        # 1. Qapı
        try:
            gate = await run_gate(ctx, topic)
        except NoModelAvailable as e:
            self.kb.finish_run(run_id, "failed")
            return RunResult(run_id, "failed", message=f"Heç bir model cavab vermədi: {e}")
        ctx.log("gate", "result", gate.__dict__)
        if not gate.allowed:
            self.kb.finish_run(run_id, "refused")
            return RunResult(run_id, "refused", message=(
                "Bu sorğu icra edilmədi: sistem konkret fərdi şəxslərin şəxsi məlumatlarını, ünvanını və ya yerini "
                f"toplamaq üçün nəzərdə tutulmayıb. ({gate.reason})"
            ))
        ctx.topic, ctx.target_kind, ctx.languages = gate.topic, gate.target_kind, gate.languages
        self.kb.update_run_meta(run_id, target_kind=gate.target_kind, languages=gate.languages, topic_normalized=gate.topic)

        # 2. Plan
        max_rooms = max(3, min(s.budget.max_tasks, s.max_workers + 2, 10))
        try:
            rooms = await plan_rooms(ctx, max_rooms)
        except (NoModelAvailable, BudgetExceeded) as e:
            from .agents.coordinator import template_rooms

            ctx.log("coordinator", "plan_template", str(e)[:200])
            rooms = template_rooms(ctx.target_kind, ctx.topic)[:max_rooms]
        for r in rooms:
            self.kb.add_task(run_id, r["room"], r["objective"], depth=0, origin="plan")
        ctx.log("orchestrator", "rooms", [f"{r['room']}: {r['objective']}" for r in rooms])

        # 3-4. İş dövrü
        await self._work_loop(ctx, budget, router)

        # 5. Yoxlama
        if not budget.exhausted() and self.kb.fact_count(run_id):
            ctx.log("orchestrator", "phase", "verification")
            try:
                await verify_facts(ctx, s.verify_max_facts, concurrency=max(2, s.max_workers // 2))
            except (NoModelAvailable, BudgetExceeded) as e:
                ctx.log("verifier", "stopped", str(e)[:200])

        # 6. Hesabat (büdcə bitsə də hesabat üçün bir neçə sorğuya icazə veririk)
        ctx.log("orchestrator", "phase", "report")
        budget.limits.max_llm_calls = max(budget.limits.max_llm_calls, budget.llm_calls + 3)
        budget.limits.max_minutes = max(budget.limits.max_minutes, budget.elapsed_minutes() + 5)
        meta = {"budget": budget.summary(), "router": router.status(), "tools": toolbox.stats}
        path = await write_report(ctx, meta)
        self.kb.update_run_meta(run_id, report=str(path), budget=budget.summary(), answer=meta.get("answer", ""))
        self.kb.finish_run(run_id, "done")
        return RunResult(run_id, "done", path, stats={
            "facts": self.kb.fact_count(run_id), "tasks": self.kb.task_counts(run_id), "answer": meta.get("answer", ""),
            "budget": budget.summary(), "router": router.status(),
        })

    async def regenerate_report(self, run_id: int) -> Path:
        run = self.kb.run(run_id)
        s = self.settings
        budget = RunBudget(s.budget)
        router = ModelRouter(self.providers, budget, cache=self.kb, cache_ttl_hours=s.llm_cache_ttl_hours)
        toolbox = self.toolbox_factory(kb=self.kb, budget=budget)
        meta = run["meta"]
        ctx = Context(self.kb, router, toolbox, s, run_id, meta.get("topic_normalized", run["topic"]),
                      target_kind=meta.get("target_kind", "general"), sensitive=meta.get("sensitive", False), on_event=self.on_event)
        return await write_report(ctx, {"budget": meta.get("budget", {})})

    # ------------------------------------------------------------- work loop
    async def _work_loop(self, ctx: Context, budget: RunBudget, router: ModelRouter) -> None:
        s = self.settings
        capacity = sum(sl.spec.max_concurrent for sl in router.slots if not sl.disabled and not (ctx.sensitive and sl.spec.trains_on_data))
        n_workers = max(1, min(s.max_workers, capacity))
        ctx.log("orchestrator", "workers", n_workers)
        running: dict[asyncio.Task, dict] = {}
        pending_leads: list[Lead] = []

        while True:
            while len(running) < n_workers and not budget.exhausted():
                task = self.kb.claim_task(ctx.run_id)
                if not task:
                    break
                ctx.log("orchestrator", "assign", {"task": task["id"], "room": task["room"], "objective": task["objective"]})
                running[asyncio.create_task(run_worker(ctx, task))] = task

            if not running:
                if pending_leads and not budget.exhausted() and await self._accept_leads(ctx, pending_leads):
                    pending_leads = []
                    continue
                break

            done, _ = await asyncio.wait(running.keys(), return_when=asyncio.FIRST_COMPLETED)
            for fut in done:
                task = running.pop(fut)
                try:
                    outcome: WorkerOutcome = fut.result()
                except Exception as e:  # bir agentin çökməsi komandanı dayandırmır
                    outcome = WorkerOutcome(status="failed", summary=f"{type(e).__name__}: {e}")
                self.kb.complete_task(task["id"], outcome.status, outcome.summary, ", ".join(sorted(outcome.models)), outcome.new_facts)
                ctx.log(f"worker#{task['id']}", "finished", {
                    "room": task["room"], "status": outcome.status, "new": outcome.new_facts,
                    "confirm": outcome.corroborations, "rejected": outcome.rejected, "leads": len(outcome.leads),
                    "models": sorted(outcome.models),
                })
                pending_leads += [l for l in outcome.leads if self._lead_allowed(ctx, l)]

            if len(pending_leads) >= TRIAGE_BATCH and not budget.exhausted():
                await self._accept_leads(ctx, pending_leads)
                pending_leads = []

        if budget.exhausted():
            skipped = self.kb.skip_pending(ctx.run_id, "büdcə bitdi")
            ctx.log("orchestrator", "budget_exhausted", {"skipped": skipped, **budget.summary()})

    def _lead_allowed(self, ctx: Context, lead: Lead) -> bool:
        s = self.settings
        if lead.depth > s.budget.max_depth:
            return False
        yields = self.kb.room_recent_yield(ctx.run_id, lead.room, s.saturation_window)
        if len(yields) >= s.saturation_window and sum(yields) == 0:
            ctx.log("orchestrator", "room_saturated", lead.room)
            return False
        return True

    async def _accept_leads(self, ctx: Context, leads: list[Lead]) -> int:
        total = sum(self.kb.task_counts(ctx.run_id).values())
        room_left = self.settings.budget.max_tasks - total
        if room_left <= 0:
            return 0
        existing = [t["objective"] for t in self.kb.tasks(ctx.run_id)]
        try:
            accepted = await triage_leads(ctx, leads[:12], existing)
        except (NoModelAvailable, BudgetExceeded):
            return 0
        added = 0
        for l in accepted[:room_left]:
            if self.kb.add_task(ctx.run_id, l.room, l.objective, depth=l.depth, parent_id=l.parent_id, origin="lead"):
                added += 1
        ctx.log("coordinator", "triage", {"proposed": len(leads), "accepted": added})
        return added

    def _emit(self, run_id: int, actor: str, kind: str, detail: Any) -> None:
        self.kb.log(run_id, actor, kind, detail)
        if self.on_event:
            self.on_event(actor, kind, detail)
