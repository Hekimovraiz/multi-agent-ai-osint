"""Analitik: ortaq dəftərdəki faktları birləşdirib mənbəli yekun hesabat yazır."""
from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from pathlib import Path

from ..budget import BudgetExceeded
from ..config import REPORTS_DIR
from ..providers.router import NoModelAvailable
from .base import Context, fill
from .prompts import ANALYST_SYSTEM

LANG_NAMES = {"az": "Azerbaijani", "en": "English", "ru": "Russian", "tr": "Turkish", "de": "German", "fr": "French"}
MAX_FACTS_FOR_ANALYST = 160
MAX_FACT_CHARS = 26000

L10N = {
    "az": {
        "title": "OSINT Araşdırma Hesabatı", "topic": "Mövzu", "date": "Tarix", "mode": "Rejim", "kind": "Mövzu tipi",
        "stats": "Statistika", "facts": "fakt", "tasks": "tapşırıq", "models": "İştirak edən modellər",
        "appendix": "Əlavə A: Faktlar cədvəli", "sources": "Əlavə B: Mənbələr", "method": "Metodologiya",
        "rating": "Reytinq", "statement": "Fakt", "src": "Mənbə", "verdict": "Yoxlama",
        "method_text": (
            "Faktlar çoxagentli sistem tərəfindən açıq mənbələrdən toplanıb. Hər fakt mənbə URL-i ilə saxlanılır; "
            "agentin görmədiyi mənbəyə istinad edən faktlar avtomatik atılıb. Reytinq Admiralty Code üzrədir: "
            "hərf mənbənin etibarlılığı (A ən yüksək, F naməlum), rəqəm məlumatın təsdiq dərəcəsidir "
            "(1 təsdiqlənmiş, 2 ehtimal ki doğru, 3 mümkün, 4 şübhəli, 5 ehtimal ki yanlış, 6 qiymətləndirilə bilməz). "
            "Yoxlama mümkün olduqda faktı tapan modeldən fərqli provayderin modeli tərəfindən aparılıb. Bu hesabat avtomatik hazırlanıb; "
            "mühüm nəticələri mənbələrdən özünüz yoxlayın."
        ),
        "fallback": "Analitik model əlçatan olmadı; faktlar otaqlar üzrə qruplaşdırılıb.",
        "answer": "Qısa cavab",
    },
}


L10N["en"] = {
    "title": "OSINT Research Report", "topic": "Topic", "date": "Date", "mode": "Mode", "kind": "Topic type",
    "stats": "Statistics", "facts": "facts", "tasks": "tasks", "models": "Models involved",
    "appendix": "Appendix A: Fact table", "sources": "Appendix B: Sources", "method": "Methodology",
    "rating": "Rating", "statement": "Fact", "src": "Source", "verdict": "Check",
    "method_text": (
        "Facts were collected from open sources by a multi-agent system. Every fact is stored with its source URL; "
        "facts citing a source the agent never observed were discarded automatically. Ratings use the Admiralty Code: "
        "letter = source reliability (A highest, F unknown), number = credibility (1 confirmed ... 6 cannot judge). "
        "Where possible, verification was done by a model from a different provider than the one that found the fact. "
        "This report is automated; verify important conclusions against the sources."
    ),
    "fallback": "Analyst model was unavailable; facts are grouped by room.",
    "answer": "Short answer",
}


def _l(lang: str) -> dict:
    return L10N["az"] if lang == "az" else L10N["en"]


def _ordered_clusters(ctx: Context) -> list[dict]:
    clusters = ctx.kb.clusters(ctx.run_id)
    clusters.sort(key=lambda c: (c["credibility"], "ABCDEF".index(c["grade"]), -len(c["domains"])))
    for i, c in enumerate(clusters, 1):
        c["fid"] = f"F{i}"
    return clusters


async def write_report(ctx: Context, meta: dict) -> Path:
    lang = ctx.settings.report_language
    t = _l(lang)
    clusters = _ordered_clusters(ctx)
    usable = [c for c in clusters if c["verdict"] != "contradicted"]

    fact_lines, total = [], 0
    for c in usable[:MAX_FACTS_FOR_ANALYST]:
        line = f"[{c['fid']}] ({c['rating']}, room={c['room']}, sources={len(c['domains'])}) {c['statement']}"
        if total + len(line) > MAX_FACT_CHARS:
            break
        fact_lines.append(line)
        total += len(line)
    contradicted = [f"[{c['fid']}] {c['statement']} — {c['verdict_note']}" for c in clusters if c["verdict"] == "contradicted"]

    body = ""
    if fact_lines:
        system = fill(ANALYST_SYSTEM, language=LANG_NAMES.get(lang, lang))
        question = ctx.kb.run(ctx.run_id)["topic"]
        user = f"USER'S QUESTION (original wording): {question}\nMAIN TOPIC: {ctx.topic}\n\nFACTS:\n" + "\n".join(fact_lines)
        if contradicted:
            user += "\n\nFACTS CONTRADICTED BY THEIR OWN SOURCE (mention as unreliable):\n" + "\n".join(contradicted[:20])
        try:
            resp = await ctx.router.complete(
                "analyst", [{"role": "system", "content": system}, {"role": "user", "content": user}],
                sensitive=ctx.sensitive, max_tokens=4000, temperature=0.3,
            )
            body = resp.text.strip()
            meta["analyst_model"] = resp.model_id
            m = re.search(r"<answer>(.*?)</answer>", body, re.S | re.I)
            if m:
                meta["answer"] = m.group(1).strip()
                body = (body[: m.start()] + body[m.end():]).strip()
                body = f"## {t['answer']}\n\n> {meta['answer']}\n\n{body}"
        except (NoModelAvailable, BudgetExceeded) as e:
            ctx.log("analyst", "fallback", str(e)[:300])
    if not body:
        body = _fallback_body(clusters, t)

    report = _assemble(ctx, meta, body, clusters, t)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    slug = "".join(ch if ch.isalnum() else "_" for ch in ctx.topic.lower())[:40].strip("_") or "report"
    path = REPORTS_DIR / f"run{ctx.run_id}_{slug}.md"
    path.write_text(report, encoding="utf-8")
    export = {"run_id": ctx.run_id, "topic": ctx.topic, "meta": meta, "facts": [
        {k: c[k] for k in ("fid", "statement", "room", "rating", "grade", "credibility", "verdict", "verdict_note", "sources", "models")}
        for c in clusters
    ], "tasks": ctx.kb.tasks(ctx.run_id)}
    path.with_suffix(".json").write_text(json.dumps(export, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return path


def _fallback_body(clusters: list[dict], t: dict) -> str:
    groups: dict[str, list[dict]] = defaultdict(list)
    for c in clusters:
        groups[c["room"] or "general"].append(c)
    out = [f"> {t['fallback']}", ""]
    for room, items in groups.items():
        out.append(f"## {room}")
        for c in items:
            out.append(f"- {c['statement']} [{c['fid']}] ({c['rating']})")
        out.append("")
    return "\n".join(out)


def _assemble(ctx: Context, meta: dict, body: str, clusters: list[dict], t: dict) -> str:
    models = sorted({m.strip() for c in clusters for f in c["facts"] for m in (f["model"] or "").split(",") if m.strip()}
                    | {r["model"] for r in meta.get("router", []) if r.get("calls")})
    counts = ctx.kb.task_counts(ctx.run_id)
    lines = [
        f"# {t['title']}",
        "",
        f"- **{t['topic']}:** {ctx.topic}",
        f"- **{t['kind']}:** {ctx.target_kind}",
        f"- **{t['date']}:** {time.strftime('%Y-%m-%d %H:%M')}",
        f"- **{t['mode']}:** {ctx.settings.mode}",
        f"- **{t['stats']}:** {len(clusters)} {t['facts']}, "
        f"{sum(counts.values())} {t['tasks']} ({', '.join(f'{k}: {v}' for k, v in counts.items())}), "
        f"LLM: {meta.get('budget', {}).get('llm_calls', '?')}, tools: {meta.get('budget', {}).get('tool_calls', '?')}, "
        f"{meta.get('budget', {}).get('minutes', '?')} min",
        f"- **{t['models']}:** {', '.join(models) or '-'}",
        "",
        "---",
        "",
        body,
        "",
        "---",
        "",
        f"## {t['appendix']}",
        "",
        f"| ID | {t['statement']} | {t['rating']} | {t['verdict']} | {t['src']} |",
        "|---|---|---|---|---|",
    ]
    for c in clusters:
        stmt = c["statement"].replace("|", "\\|").replace("\n", " ")
        srcs = " ".join(f"[{i}]({u})" for i, u in enumerate(c["sources"][:4], 1))
        lines.append(f"| {c['fid']} | {stmt} | {c['rating']} | {c['verdict'] or '-'} | {srcs} |")
    lines += ["", f"## {t['sources']}", ""]
    all_sources = sorted({u for c in clusters for u in c["sources"]})
    from ..kb.reliability import source_grade

    for u in all_sources:
        lines.append(f"- [{source_grade(u)}] {u}")
    lines += ["", f"## {t['method']}", "", t["method_text"], ""]
    return "\n".join(lines)
