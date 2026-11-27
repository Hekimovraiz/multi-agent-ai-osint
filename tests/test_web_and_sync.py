"""Web API, model discovery heuristics and short-answer extraction (offline)."""
from __future__ import annotations

import asyncio
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from osint.sync import guess_tier


@pytest.mark.parametrize("name,tier", [
    ("openai/gpt-oss-120b", 1),
    ("llama-3.3-70b-versatile", 1),
    ("gemini-2.5-flash", 1),
    ("gemini-2.5-flash-lite", 3),
    ("openai/gpt-oss-20b", 3),
    ("llama-3.1-8b-instant", 3),
    ("gpt-4.1-mini", 3),
    ("qwen/qwen3-32b", 2),
])
def test_guess_tier(name, tier):
    assert guess_tier(name) == tier


@pytest.fixture()
def server(tmp_path, monkeypatch):
    from http.server import ThreadingHTTPServer

    from osint import config, web

    real_load = config.Settings.load

    def load(mode=None):
        s = real_load(mode)
        s.db_path = str(tmp_path / "test.db")
        return s

    monkeypatch.setattr(web.Settings, "load", staticmethod(load))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read()


def _post(url, body, ctype="application/json"):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_index_and_status(server):
    code, body = _get(server + "/")
    assert code == 200 and b"Multi-Agent AI OSINT" in body
    code, body = _get(server + "/api/status")
    data = json.loads(body)
    assert code == 200 and data["providers"] and data["tools"] and "quick" in data["modes"]
    assert all("key_env" in p for p in data["providers"])
    assert not any("api_key" in p for p in data["providers"])  # keys are never exposed


def test_runs_empty(server):
    code, body = _get(server + "/api/runs")
    assert code == 200 and json.loads(body) == []


def test_research_validation(server):
    code, data = _post(server + "/api/research", {"topic": "ab"})
    assert code == 400
    code, data = _post(server + "/api/research", {"topic": "valid topic"}, ctype="text/plain")
    assert code == 415


def test_unknown_routes(server):
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(server + "/api/nope")
    assert e.value.code == 404


def test_demo_report_has_short_answer(tmp_path, monkeypatch):
    from osint.agents import analyst
    from osint.demo import run_demo

    monkeypatch.setattr(analyst, "REPORTS_DIR", tmp_path)
    assert asyncio.run(run_demo()) == 0
    text = next(tmp_path.glob("*.md")).read_text(encoding="utf-8")
    assert "## Short answer" in text and "<answer>" not in text
    data = json.loads(next(tmp_path.glob("*.json")).read_text(encoding="utf-8"))
    assert data["meta"]["answer"].startswith("Acme Corporation was founded")
