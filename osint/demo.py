"""Offline demo: no internet and no API keys needed.

Runs the whole pipeline with fake providers (one of them deliberately returns
HTTP 429 so the fallback is visible) and fake tools over a fictional company:
gate -> plan -> parallel agents -> knowledge base -> leads -> verification -> report.
Use it to check that everything still works after a change:  python -m osint demo
"""
from __future__ import annotations

import json
import re
import tempfile
from pathlib import Path

from .config import Budget, Settings
from .providers.base import ModelSpec, ProviderSpec
from .providers.fake import FakeProvider
from .providers.registry import build_providers
from .tools.base import Tool, ToolBox, ToolResult

PAGES = {
    "https://example.org/acme-history": (
        "Acme Corporation - company history",
        "Acme Corporation was founded in 1998 in Baku by a group of engineers. "
        "In 2015 the company opened an office in Istanbul. The company employs about 450 people.",
    ),
    "https://news.example.com/acme-2024": (
        "Acme signs new supply contract",
        "In March 2024 Acme Corporation signed a supply contract with Example Energy Ltd worth 12 million dollars. "
        "Acme Corporation was founded in 1998 in Baku.",
    ),
    "https://registry.example.gov/acme": (
        "Business registry record",
        "Registry record: Acme Corporation, registered 1998-04-12, legal form LLC, status active.",
    ),
}


def _search(query: str, num: int = 8, lang: str = "") -> ToolResult:
    urls = list(PAGES)
    k = sum(map(ord, query)) % len(urls)
    order = urls[k:] + urls[:k]
    text = "\n".join(f"{i}. {PAGES[u][0]}\n   URL: {u}\n   {PAGES[u][1][:90]}" for i, u in enumerate(order, 1))
    return ToolResult("[demo]\n" + text, urls=order, titles={u: PAGES[u][0] for u in order})


async def demo_web_search(query: str, num: int = 8, lang: str = "") -> ToolResult:
    return _search(query, num, lang)


async def demo_fetch(url: str) -> ToolResult:
    if url not in PAGES:
        return ToolResult(f"HTTP 404 {url}", ok=False)
    title, text = PAGES[url]
    return ToolResult(f"URL: {url}\nTitle: {title}\n\n{text}", urls=[url], titles={url: title}, page_texts={url: text})


def demo_toolbox(kb=None, budget=None, ttl_hours: float = 1.0, max_chars: int = 4000) -> ToolBox:
    box = ToolBox(kb=kb, budget=budget, ttl_hours=ttl_hours, max_chars=max_chars)
    box.register(Tool("web_search", "demo search", {"query": "string", "num": "int (optional)", "lang": "string (optional)"},
                      demo_web_search, visit_kind="query", visit_arg="query"))
    box.register(Tool("fetch_page", "demo page reader", {"url": "string"}, demo_fetch, visit_kind="url", visit_arg="url"))
    return box


def demo_script(model: ModelSpec, req) -> str:
    system = req.messages[0]["content"]
    convo = "\n".join(m["content"] for m in req.messages[1:])
    if "ROLE: GATE" in system:
        return json.dumps({"target_kind": "organization", "allowed": True, "reason": "company", "normalized_topic": "Acme Corporation", "languages": ["en", "az"]})
    if "ROLE: COORDINATOR_PLAN" in system:
        return "Plan:\n```json\n" + json.dumps({"topic_type": "organization", "rooms": [
            {"room": "identity", "objective": "Acme Corporation: registration details and founding date"},
            {"room": "news", "objective": "Acme Corporation: recent news and contracts"},
            {"room": "offices", "objective": "Acme Corporation: offices and headcount"},
        ]}) + "\n```"
    if "ROLE: COORDINATOR_TRIAGE" in system:
        return json.dumps({"accept": [1]})
    if "ROLE: WORKER" in system:
        observations = convo.count("OBSERVATION (")
        if observations == 0:
            obj = re.search(r"OBJECTIVE: (.*)", convo)
            return json.dumps({"thought": "searching", "action": "web_search", "args": {"query": (obj.group(1) if obj else "Acme")[:80]}})
        if observations == 1:
            urls = re.findall(r"URL: (https?://\S+)", convo)
            return json.dumps({"thought": "opening the source", "action": "fetch_page", "args": {"url": urls[0]}})
        url = re.findall(r"OBSERVATION \(fetch_page\):\n(?:QEYD[^\n]*\n)?URL: (\S+)", convo)[-1]
        sentences = [s.strip() + "." for s in PAGES[url][1].split(". ") if s.strip()]
        facts = [{"statement": s.rstrip("."), "source_url": url, "quote": s} for s in sentences[:2]]
        facts.append({"statement": "Acme has 10 000 employees worldwide", "source_url": "https://invented.example/fake", "quote": "-"})
        return json.dumps({"thought": "done", "action": "finish", "args": {
            "facts": facts,
            "leads": [{"room": "partners", "objective": "Details of the supply contract between Acme Corporation and Example Energy Ltd"}],
            "summary": f"{len(facts) - 1} facts from {url}.",
        }})
    if "ROLE: VERIFIER" in system:
        return json.dumps({"verdict": "supported", "note": "stated in the source text"})
    if "ROLE: ANALYST" in system:
        ids = re.findall(r"\[(F\d+)\]", convo)
        cites = "".join(f"[{i}]" for i in ids[:2])
        return ("<answer>Acme Corporation was founded in Baku in 1998 and is registered as an active LLC " + cites + ".</answer>\n"
                "## Executive summary\n\n- Acme Corporation was founded in Baku in 1998 " + cites + "\n"
                "- This is a demo report built from fictional pages. Add API keys to run real research.\n")
    return "{}"


async def run_demo() -> int:
    from .cli import _run_research

    FakeProvider.script = staticmethod(demo_script)  # type: ignore[assignment]
    specs = [
        ProviderSpec(id="alpha", adapter="fake", models=[ModelSpec("alpha", "strong", tier=1, rpm=100, max_concurrent=3, trains_on_data=False)]),
        ProviderSpec(id="beta", adapter="fake", models=[ModelSpec("beta", "medium", tier=2, rpm=100, max_concurrent=1, trains_on_data=False)]),
        ProviderSpec(id="gamma", adapter="fake", models=[ModelSpec("gamma", "light", tier=3, rpm=100, max_concurrent=3, trains_on_data=False)],
                     extra={"fail_plan": {"light": ["429", "429"]}}),
    ]
    providers = build_providers(specs)
    settings = Settings(mode="demo", max_workers=3, report_language="en", budget=Budget(max_llm_calls=80, max_tool_calls=80, max_tasks=6, max_depth=1, max_minutes=2, worker_steps=4))
    settings.db_path = str(Path(tempfile.mkdtemp()) / "demo.db")
    print("DEMO: 3 fake providers (one returns 429 on purpose), fake tools, no internet needed.\n")
    return await _run_research(settings, providers, "Acme Corporation", False, False, toolbox_factory=demo_toolbox)
