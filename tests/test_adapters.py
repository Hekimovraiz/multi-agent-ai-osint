"""Real adapterlərin və alətlərin cavab emalı (şəbəkə saxta cavablarla əvəzlənir)."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest

from osint import net
from osint.providers.base import ChatRequest, ModelNotFoundError, ModelSpec, ProviderSpec, RateLimitError
from osint.providers.openai_compat import OpenAICompatProvider
from osint.tools import sources, web


def fake_net(monkeypatch, handler):
    def _sync(method, url, headers, data, timeout, max_bytes):
        status, body, hdrs = handler(method, url, headers, data)
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        return net.HttpResponse(status, hdrs or {"content-type": "application/json"}, body.encode(), url)

    monkeypatch.setattr(net, "_request_sync", _sync)


def _provider():
    spec = ProviderSpec(id="groq", adapter="openai_compat", base_url="https://api.example/v1", api_key_env="X_KEY")
    return OpenAICompatProvider(spec), ModelSpec("groq", "llama", json_mode=True)


def test_openai_compat_success(monkeypatch):
    monkeypatch.setenv("X_KEY", "secret")
    seen = {}

    def h(method, url, headers, data):
        seen.update(url=url, auth=headers.get("Authorization"), payload=json.loads(data))
        return 200, {"choices": [{"message": {"content": '{"ok": true}'}}], "usage": {"prompt_tokens": 5, "completion_tokens": 3}}, None

    fake_net(monkeypatch, h)
    p, m = _provider()
    r = asyncio.run(p.chat(m, ChatRequest(messages=[{"role": "user", "content": "hi"}], json=True)))
    assert r.text == '{"ok": true}' and r.prompt_tokens == 5
    assert seen["url"].endswith("/chat/completions") and seen["auth"] == "Bearer secret"
    assert seen["payload"]["response_format"] == {"type": "json_object"}


@pytest.mark.parametrize("status,body,exc", [
    (429, "rate limit", RateLimitError),
    (404, "not found", ModelNotFoundError),
    (400, '{"error": "The model `x` does not exist"}', ModelNotFoundError),
])
def test_openai_compat_errors(monkeypatch, status, body, exc):
    fake_net(monkeypatch, lambda *a: (status, body, {"retry-after": "7"}))
    p, m = _provider()
    with pytest.raises(exc) as ei:
        asyncio.run(p.chat(m, ChatRequest(messages=[{"role": "user", "content": "hi"}])))
    if exc is RateLimitError:
        assert ei.value.retry_after == 7


def test_ddg_html_parse(monkeypatch):
    monkeypatch.delenv("SEARXNG_URL", raising=False)
    monkeypatch.delenv("BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    html = """<div class="result"><a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fen.wikipedia.org%2Fwiki%2FBaku&rut=x">Baku - Wikipedia</a>
              <a class="result__snippet">Baku is the capital of Azerbaijan.</a></div>"""
    fake_net(monkeypatch, lambda *a: (200, html, {"content-type": "text/html"}))
    r = asyncio.run(web._ddg_html("Baku", 5, ""))
    assert r[0]["url"] == "https://en.wikipedia.org/wiki/Baku"
    assert "capital" in r[0]["snippet"]


def test_fetch_page_extracts_text(monkeypatch):
    html = "<html><head><title>T</title><script>x()</script></head><body><nav>menu</nav><article><p>" + "Real content sentence. " * 10 + "</p></article></body></html>"
    fake_net(monkeypatch, lambda *a: (200, html, {"content-type": "text/html; charset=utf-8"}))
    r = asyncio.run(web.fetch_page("https://site.example/a"))
    assert r.ok and "Real content" in r.text and "x()" not in r.text and "menu" not in r.text
    assert r.page_texts


def test_wikipedia_search_parse(monkeypatch):
    body = {"query": {"search": [{"title": "Baku", "snippet": "<span>capital</span> city"}]}}
    fake_net(monkeypatch, lambda *a: (200, body, None))
    r = asyncio.run(sources.wikipedia_search("Baku", "en"))
    assert r.urls == ["https://en.wikipedia.org/wiki/Baku"] and "capital city" in r.text


def test_cert_search_parse(monkeypatch):
    body = [{"name_value": "a.example.com\n*.example.com", "issuer_name": "C=US, O=Let's Encrypt, CN=R3", "not_before": "2020-01-01"},
            {"name_value": "b.example.com", "issuer_name": "O=DigiCert", "not_before": "2019-05-05"}]
    fake_net(monkeypatch, lambda *a: (200, body, None))
    r = asyncio.run(sources.cert_search("example.com"))
    assert "a.example.com" in r.text and "b.example.com" in r.text and "2019-05-05" in r.text
