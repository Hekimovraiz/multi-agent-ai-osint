"""Yoxlayıcı agent: faktın mənbəsini açır və faktı tapan modeldən FƏRQLİ provayderin modelinə yoxlatdırır."""
from __future__ import annotations

import asyncio

from ..budget import BudgetExceeded
from ..providers.router import NoModelAvailable
from ..textutil import truncate
from .base import Context, JsonReplyError, ask_json
from .prompts import VERIFIER_SYSTEM

VERDICTS = {"supported", "contradicted", "not_found"}


def _priority(c: dict) -> tuple:
    # əvvəl tək mənbəli və sitatı təsdiqlənməmiş faktlar, sonra zəif mənbəlilər
    single = 0 if len(c["domains"]) <= 1 else 1
    qv = 1 if any(f["quote_verified"] for f in c["facts"]) else 0
    return (single, qv, "ABCDEF".index(c["grade"]) * -1)


async def verify_facts(ctx: Context, limit: int, concurrency: int = 4) -> dict[str, int]:
    clusters = [c for c in ctx.kb.clusters(ctx.run_id) if not c["verdict"] and c["sources"]]
    clusters.sort(key=_priority)
    clusters = clusters[:limit]
    stats = {v: 0 for v in VERDICTS} | {"skipped": 0}
    sem = asyncio.Semaphore(concurrency)

    async def check(c: dict) -> None:
        async with sem:
            url = c["sources"][0]
            try:
                result, _ = await ctx.tools.call("fetch_page", {"url": url}, run_id=None, actor="verifier")
            except BudgetExceeded:
                stats["skipped"] += 1
                return
            text = next(iter(result.page_texts.values()), "") if result.page_texts else ""
            if not result.ok or len(text) < 40:
                stats["skipped"] += 1
                return
            providers = {m.split("/")[0].strip() for f in c["facts"] for m in (f["model"] or "").split(",") if m.strip()}
            user = f"CLAIM: {c['statement']}\n\nSOURCE URL: {url}\nSOURCE TEXT:\n{truncate(text, 9000)}"
            try:
                data, resp = await ask_json(ctx, "verifier", VERIFIER_SYSTEM, user, max_tokens=200, avoid_providers=providers)
            except (JsonReplyError, NoModelAvailable, BudgetExceeded):
                stats["skipped"] += 1
                return
            verdict = str(data.get("verdict", "")).strip().lower() if isinstance(data, dict) else ""
            if verdict not in VERDICTS:
                stats["skipped"] += 1
                return
            ctx.kb.set_verdict(c["id"], verdict, f"{data.get('note', '')} (yoxlayan: {resp.model_id})")
            stats[verdict] += 1

    await asyncio.gather(*(check(c) for c in clusters))
    ctx.log("verifier", "done", stats)
    return stats
