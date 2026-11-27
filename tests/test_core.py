"""Əsas testlər: python -m pytest -q  (internet və API açarı tələb etmir)"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from osint.agents.gate import rule_check
from osint.budget import RunBudget
from osint.config import Budget, load_yaml
from osint.kb.store import KnowledgeBase
from osint.providers.base import ModelSpec, ProviderSpec
from osint.providers.fake import FakeProvider
from osint.providers.registry import build_providers, parse_providers
from osint.providers.router import ModelRouter, NoModelAvailable
from osint.textutil import extract_json, normalize_url, quote_in_text


# ------------------------------------------------------------------ textutil
@pytest.mark.parametrize("text", [
    '{"a": 1}',
    'Sure! ```json\n{"a": 1}\n```',
    '<think>hmm {"x":2}</think> Result: {"a": 1,}',
    'prefix text {"a": 1} suffix',
])
def test_extract_json(text):
    assert extract_json(text)["a"] == 1


def test_extract_json_fails_cleanly():
    with pytest.raises(ValueError):
        extract_json("no json here")


def test_quote_in_text():
    page = "The company was founded in 1998 in Baku by a group of engineers and grew quickly."
    assert quote_in_text("founded in 1998 in Baku", page)
    assert quote_in_text("The company was founded in 1998 in Baku by engineers", page)
    assert not quote_in_text("acquired by Google in 2010 for billions", page)


def test_normalize_url():
    assert normalize_url("https://www.Example.com/a/?utm_source=x") == "example.com/a"
    assert normalize_url("http://example.com/a") == normalize_url("https://example.com/a/")


# ------------------------------------------------------------------------ KB
def test_fact_dedup_and_corroboration():
    kb = KnowledgeBase(":memory:")
    run = kb.create_run("t")
    s1, c1 = kb.add_fact(run, "Acme was founded in 1998 in Baku", "https://a.com/x", quote_verified=True)
    s2, c2 = kb.add_fact(run, "Acme was founded in 1998 in Baku", "https://a.com/x")
    s3, c3 = kb.add_fact(run, "Acme was founded in Baku in 1998.", "https://b.org/y")
    assert (s1, s2, s3) == ("new", "duplicate", "corroborates")
    assert c1 == c2 == c3
    cl = kb.clusters(run)[0]
    assert len(cl["domains"]) == 2 and cl["credibility"] in (2, 3)


def test_task_dedup_and_claim():
    kb = KnowledgeBase(":memory:")
    run = kb.create_run("t")
    assert kb.add_task(run, "news", "Acme: latest news and events") is not None
    assert kb.add_task(run, "news2", "Acme: latest news and events.") is None
    assert kb.add_task(run, "legal", "Acme court cases and sanctions") is not None
    a, b, c = kb.claim_task(run), kb.claim_task(run), kb.claim_task(run)
    assert a["id"] != b["id"] and c is None


def test_visited():
    kb = KnowledgeBase(":memory:")
    run = kb.create_run("t")
    assert kb.mark_visited(run, "query", "x") is True
    assert kb.mark_visited(run, "query", "x") is False


# -------------------------------------------------------------------- router
def _router(fail_plan=None, sensitive_flags=(False, False), budget=None):
    FakeProvider.script = staticmethod(lambda m, r: json.dumps({"model": m.id}))
    specs = [
        ProviderSpec(id="p1", adapter="fake", models=[ModelSpec("p1", "a", tier=1, trains_on_data=sensitive_flags[0])],
                     extra={"fail_plan": fail_plan or {}}),
        ProviderSpec(id="p2", adapter="fake", models=[ModelSpec("p2", "b", tier=1, trains_on_data=sensitive_flags[1])]),
    ]
    return ModelRouter(build_providers(specs), budget=budget, max_wait=2)


def test_router_fallback_on_429():
    r = _router(fail_plan={"a": ["429"]})
    resp = asyncio.run(r.complete("coordinator", [{"role": "user", "content": "x"}]))
    assert resp.model_id == "p2/b"
    assert r.slots[0].errors == 1


def test_router_sensitive_excludes_training_providers():
    r = _router(sensitive_flags=(True, False))
    for _ in range(3):
        resp = asyncio.run(r.complete("coordinator", [{"role": "user", "content": "y"}], sensitive=True))
        assert resp.model_id == "p2/b"


def test_router_budget():
    from osint.budget import BudgetExceeded

    r = _router(budget=RunBudget(Budget(max_llm_calls=1)))
    asyncio.run(r.complete("coordinator", [{"role": "user", "content": "1"}]))
    with pytest.raises(BudgetExceeded):
        asyncio.run(r.complete("coordinator", [{"role": "user", "content": "2"}]))


def test_router_all_fail():
    r = _router(fail_plan={"a": ["500"] * 20})
    r.slots[1].disabled = "test"
    with pytest.raises(NoModelAvailable):
        asyncio.run(r.complete("coordinator", [{"role": "user", "content": "z"}]))


# ---------------------------------------------------------------------- gate
def test_gate_rules():
    assert rule_check("Əli Məmmədovun ev ünvanı").allowed is False
    assert rule_check("where does John Smith live").allowed is False
    assert rule_check("example.com").target_kind == "domain_or_infra"
    assert rule_check("Azərbaycanda bərpa olunan enerji") is None


# ------------------------------------------------------------------- config
def test_providers_yaml_parses():
    specs = parse_providers(load_yaml("providers.yaml"))
    assert len(specs) >= 10
    for s in specs:
        assert s.models, s.id
        for m in s.models:
            assert m.tier in (1, 2, 3)


# ---------------------------------------------------------------------- e2e
def test_demo_end_to_end(tmp_path, monkeypatch):
    from osint import config
    from osint.agents import analyst
    from osint.demo import run_demo

    monkeypatch.setattr(analyst, "REPORTS_DIR", tmp_path)
    assert asyncio.run(run_demo()) == 0
    reports = list(tmp_path.glob("*.md"))
    assert reports
    text = reports[0].read_text(encoding="utf-8")
    assert "1998" in text
    assert "10 000 employees" not in text  # hallusinasiya edilmiş fakt atılmalıdır
