"""İşçi agent ("xadimə"): bir otağı (tapşırığı) addım-addım araşdırır.

Hər addımda model JSON ilə alət seçir, alət icra olunur, nəticə modelə qaytarılır.
Bu "JSON action" protokolu native tool-calling dəstəkləməyən modellərlə də işləyir,
ona görə 30-40 fərqli provayderin hamısı eyni işçi kodu ilə işləyə bilir.

Hallusinasiyaya qarşı qorunma:
  - Faktın source_url-i bu agentin alət nəticələrində görünməyibsə, fakt atılır.
  - Sitat mənbə mətnində tapılırsa, fakt "quote_verified" işarələnir.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..budget import BudgetExceeded
from ..providers.router import NoModelAvailable
from ..textutil import normalize_url, quote_in_text
from .base import Context, JsonReplyError, ask_json, fill
from .coordinator import Lead, _clean_room
from .prompts import WORKER_SYSTEM

PII_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|\+?\d[\d\s().-]{8,}\d")
OLD_OBS_CHARS = 700


@dataclass
class WorkerOutcome:
    status: str = "done"
    new_facts: int = 0
    corroborations: int = 0
    rejected: int = 0
    leads: list[Lead] = field(default_factory=list)
    summary: str = ""
    models: set[str] = field(default_factory=set)
    steps: int = 0


def _initial_brief(ctx: Context, task: dict) -> str:
    known = ctx.kb.facts_digest(ctx.run_id, limit=20, query=task["objective"])
    searches = ctx.kb.visited(ctx.run_id, "query", limit=30)
    urls = ctx.kb.visited(ctx.run_id, "url", limit=20)
    parts = [
        f"MAIN TOPIC: {ctx.topic}",
        f"YOUR ROOM: {task['room']}",
        f"OBJECTIVE: {task['objective']}",
        f"RELEVANT SOURCE LANGUAGES: {', '.join(ctx.languages) or 'en'}",
        "",
        "Already known (do not restate, look for new info or independent confirmation):",
        "\n".join(known) if known else "- (nothing yet)",
        "",
        "Already done by the team (searches):",
        "\n".join(f"- {s}" for s in searches) if searches else "- (none)",
        "",
        "Already opened by the team (URLs):",
        "\n".join(f"- {u}" for u in urls) if urls else "- (none)",
        "",
        "Start now. Reply with one JSON action.",
    ]
    return "\n".join(parts)


def _compress_history(history: list[dict[str, str]]) -> list[dict[str, str]]:
    """Köhnə müşahidələri qısaldır ki, kiçik kontekstli modellər də işləyə bilsin."""
    out = []
    obs_idx = [i for i, m in enumerate(history) if m["role"] == "user" and m["content"].startswith("OBSERVATION")]
    keep_full = set(obs_idx[-2:])
    for i, m in enumerate(history):
        if i in obs_idx and i not in keep_full and len(m["content"]) > OLD_OBS_CHARS:
            out.append({"role": "user", "content": m["content"][:OLD_OBS_CHARS] + "\n...[qısaldıldı]"})
        else:
            out.append(m)
    return out


async def run_worker(ctx: Context, task: dict) -> WorkerOutcome:
    out = WorkerOutcome()
    max_steps = ctx.settings.budget.worker_steps
    system = fill(WORKER_SYSTEM, tools=ctx.tools.describe(), max_steps=max_steps)
    actor = f"worker#{task['id']}"

    seen_urls: dict[str, str] = {}      # normalize_url -> original url
    page_texts: dict[str, str] = {}     # normalize_url -> text
    obs_corpus: list[str] = []
    history: list[dict[str, str]] = []
    user_msg = _initial_brief(ctx, task)
    final: dict[str, Any] | None = None

    for step in range(max_steps + 1):
        if step == max_steps:
            user_msg = (user_msg + "\n\n" if user_msg else "") + "STEP LIMIT REACHED. Reply now with the finish action and all facts found so far."
        try:
            data, resp = await ask_json(ctx, "worker", system, user_msg, history=_compress_history(history), max_tokens=1800, use_cache=(step == 0))
        except (JsonReplyError, NoModelAvailable, BudgetExceeded) as e:
            ctx.log(actor, "worker_error", str(e)[:300])
            out.status = "failed" if not obs_corpus else "partial"
            break
        out.models.add(resp.model_id.replace(" (cache)", ""))
        out.steps = step + 1
        history += [{"role": "user", "content": user_msg}, {"role": "assistant", "content": resp.text[:4000]}]

        if not isinstance(data, dict):
            user_msg = "OBSERVATION: invalid reply format. Reply with one JSON object with keys thought, action, args."
            continue
        action = str(data.get("action", "")).strip()
        args = data.get("args") or {}
        if not isinstance(args, dict):
            args = {}

        if action == "finish" or step == max_steps:
            final = args if action == "finish" else (args if "facts" in args else None)
            break

        if action not in ctx.tools.tools:
            user_msg = f"OBSERVATION: unknown action '{action}'. Use one of: {', '.join(ctx.tools.tools)}, finish."
            continue
        try:
            result, note = await ctx.tools.call(action, args, run_id=ctx.run_id, actor=actor)
        except BudgetExceeded:
            user_msg = "OBSERVATION: tool budget exhausted. Reply now with the finish action."
            continue
        ctx.log(actor, "tool", {"tool": action, "args": args, "ok": result.ok, "model": resp.model_id})
        for u in result.urls:
            seen_urls.setdefault(normalize_url(u), u)
            ctx.kb.upsert_source(u, result.titles.get(u, ""))
        for u, txt in result.page_texts.items():
            page_texts[normalize_url(u)] = txt
            seen_urls.setdefault(normalize_url(u), u)
        obs_corpus.append(result.text)
        user_msg = f"OBSERVATION ({action}):\n{(note + chr(10)) if note else ''}{result.text}"

    if final is None:
        out.summary = "Agent yekun cavab vermədi."
        if out.status == "done":
            out.status = "partial"
        return out

    corpus = "\n".join(obs_corpus)
    for f in final.get("facts", []) or []:
        if not isinstance(f, dict):
            continue
        statement = str(f.get("statement", "")).strip()
        url = str(f.get("source_url", "")).strip()
        quote = str(f.get("quote", "")).strip()
        if not statement:
            continue
        key = normalize_url(url)
        if not url or key not in seen_urls:
            out.rejected += 1
            ctx.log(actor, "fact_rejected", {"reason": "source not observed", "statement": statement[:200], "url": url})
            continue
        if ctx.target_kind == "public_figure" and PII_RE.search(statement):
            out.rejected += 1
            ctx.log(actor, "fact_rejected", {"reason": "personal contact data", "statement": "[redacted]"})
            continue
        verified = quote_in_text(quote, page_texts.get(key, "")) or quote_in_text(quote, corpus)
        status, _ = ctx.kb.add_fact(
            ctx.run_id, statement, source_url=seen_urls[key], quote=quote, task_id=task["id"],
            room=task["room"], model=", ".join(sorted(out.models)), quote_verified=verified,
        )
        if status == "new":
            out.new_facts += 1
        elif status == "corroborates":
            out.corroborations += 1

    for lead in final.get("leads", []) or []:
        if isinstance(lead, dict) and str(lead.get("objective", "")).strip():
            out.leads.append(Lead(_clean_room(lead.get("room", task["room"])), str(lead["objective"]).strip()[:300], task["depth"] + 1, task["id"]))
    out.summary = str(final.get("summary", ""))[:1000]
    return out
