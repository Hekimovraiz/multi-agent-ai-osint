"""Bütün alətləri ToolBox-a qeydiyyatdan keçirir.

Yeni alət əlavə etmək: async funksiya yazın (ToolResult qaytarsın) və
aşağıda box.register(Tool(...)) ilə qoşun.
"""
from __future__ import annotations

from .base import Tool, ToolBox, ToolResult  # noqa: F401
from . import sources, web


def build_toolbox(kb=None, budget=None, ttl_hours: float = 12.0, max_chars: int = 5000) -> ToolBox:
    box = ToolBox(kb=kb, budget=budget, ttl_hours=ttl_hours, max_chars=max_chars)
    box.register(Tool(
        "web_search", "General web search. Query in several languages and from different angles.",
        {"query": "string", "num": "int (optional, default 8)", "lang": "string (optional, e.g. 'ru-ru', 'tr-tr')"},
        web.web_search, concurrency=2, min_interval=1.5, visit_kind="query", visit_arg="query",
    ))
    box.register(Tool(
        "fetch_page", "Opens a URL and reads the page text. Always open the source before stating a fact.",
        {"url": "string"}, web.fetch_page, concurrency=6, visit_kind="url", visit_arg="url",
    ))
    box.register(Tool(
        "news_search", "GDELT worldwide news search (100+ languages). timespan: '1w','1m','3m','1y'.",
        {"query": "string", "timespan": "string (optional, default 3m)"},
        sources.news_search, concurrency=1, min_interval=5.0, visit_kind="query", visit_arg="query",
    ))
    box.register(Tool(
        "wikipedia_search", "Wikipedia search. lang: 'en','az','ru','tr' etc.",
        {"query": "string", "lang": "string (optional, default en)"},
        sources.wikipedia_search, concurrency=3, visit_kind="query", visit_arg="query",
    ))
    box.register(Tool(
        "wikipedia_page", "Full text of a Wikipedia article (by title).",
        {"title": "string", "lang": "string (optional, default en)"},
        sources.wikipedia_page, concurrency=3, visit_kind="url", visit_arg="title",
    ))
    box.register(Tool(
        "github_search", "GitHub search. kind: repositories | users | issues.",
        {"query": "string", "kind": "string (optional)"},
        sources.github_search, concurrency=1, min_interval=6.0, visit_kind="query", visit_arg="query",
    ))
    box.register(Tool(
        "wayback", "First and latest Internet Archive snapshots of a site.",
        {"url": "string"}, sources.wayback, concurrency=2,
    ))
    box.register(Tool(
        "rdap", "Domain or IP registration data (creation date, registrar, nameservers).",
        {"target": "string (domain or IP)"}, sources.rdap, concurrency=2,
    ))
    box.register(Tool(
        "dns_lookup", "DNS records. record_type: A, AAAA, MX, NS, TXT, CNAME (comma-separated).",
        {"name": "string", "record_type": "string (optional, default A)"}, sources.dns_lookup, concurrency=4,
    ))
    box.register(Tool(
        "cert_search", "Certificate Transparency (crt.sh): subdomains and certificate history of a domain.",
        {"domain": "string"}, sources.cert_search, concurrency=1, min_interval=3.0,
    ))
    return box
