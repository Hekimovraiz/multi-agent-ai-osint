"""Veb axtarış və səhifə oxuma alətləri.

web_search bir neçə backend-i növbə ilə sınayır (biri işləməsə, digərinə keçir):
  1. SearXNG   (SEARXNG_URL varsa — öz serverinizdə, limitsiz, pulsuz)
  2. Tavily    (TAVILY_API_KEY)
  3. Exa       (EXA_API_KEY)
  4. Brave     (BRAVE_API_KEY)
  5. Jina      (JINA_API_KEY)
  6. ddgs      (Python paketi quraşdırılıbsa)
  7. DuckDuckGo HTML (heç bir açar tələb etmir, ehtiyat variant)

fetch_page birbaşa açılmayan və ya JavaScript ilə yüklənən səhifələr üçün
JINA_API_KEY varsa Jina Reader-ə (r.jina.ai) keçir.
"""
from __future__ import annotations

import asyncio
import os
import re
from urllib.parse import parse_qs, unquote, urlparse

from .. import net
from .base import ToolResult

PAGE_TEXT_LIMIT = 30000


# ----------------------------------------------------------------- HTML → mətn
def html_to_text(html: str) -> tuple[str, str]:
    """(başlıq, təmiz mətn) qaytarır."""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        title = (soup.title.string or "").strip() if soup.title and soup.title.string else ""
        for tag in soup(["script", "style", "noscript", "svg", "iframe", "form", "nav", "footer", "header", "aside"]):
            tag.decompose()
        main = soup.find("article") or soup.find("main") or soup.body or soup
        text = main.get_text("\n", strip=True)
    except ImportError:
        m = re.search(r"<title[^>]*>(.*?)</title>", html, re.S | re.I)
        title = re.sub(r"\s+", " ", m.group(1)).strip() if m else ""
        text = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
        text = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>", "\n", text, flags=re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        import html as htmllib

        text = htmllib.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    lines = [ln for ln in lines if len(ln) > 1]
    return title, "\n".join(lines)


def _format_results(results: list[dict], backend: str) -> ToolResult:
    if not results:
        return ToolResult(f"[{backend}] nəticə tapılmadı.", ok=True)
    lines, urls, titles = [], [], {}
    for i, r in enumerate(results, 1):
        url = r.get("url", "")
        title = r.get("title", "").strip()
        snippet = re.sub(r"\s+", " ", r.get("snippet", "")).strip()
        lines.append(f"{i}. {title}\n   URL: {url}\n   {snippet}")
        if url:
            urls.append(url)
            titles[url] = title
    return ToolResult(f"[{backend}]\n" + "\n".join(lines), urls=urls, titles=titles)


# -------------------------------------------------------------- search backends
async def _searxng(query: str, n: int, lang: str) -> list[dict]:
    base = os.environ.get("SEARXNG_URL", "").rstrip("/")
    resp = await net.get(f"{base}/search", params={"q": query, "format": "json", "language": lang or "all"}, timeout=20)
    if not resp.ok:
        raise RuntimeError(f"searxng {resp.status}")
    return [{"url": r.get("url", ""), "title": r.get("title", ""), "snippet": r.get("content", "")} for r in resp.json().get("results", [])[:n]]


async def _brave(query: str, n: int, lang: str) -> list[dict]:
    resp = await net.get(
        "https://api.search.brave.com/res/v1/web/search",
        params={"q": query, "count": min(n, 20)},
        headers={"X-Subscription-Token": os.environ["BRAVE_API_KEY"], "Accept": "application/json"},
        timeout=20,
    )
    if not resp.ok:
        raise RuntimeError(f"brave {resp.status}")
    return [
        {"url": r.get("url", ""), "title": r.get("title", ""), "snippet": re.sub(r"<[^>]+>", "", r.get("description", ""))}
        for r in resp.json().get("web", {}).get("results", [])[:n]
    ]


async def _tavily(query: str, n: int, lang: str) -> list[dict]:
    resp = await net.post(
        "https://api.tavily.com/search",
        headers={"Authorization": f"Bearer {os.environ['TAVILY_API_KEY']}"},
        json_body={"api_key": os.environ["TAVILY_API_KEY"], "query": query, "max_results": min(n, 10)},
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"tavily {resp.status}")
    return [{"url": r.get("url", ""), "title": r.get("title", ""), "snippet": r.get("content", "")} for r in resp.json().get("results", [])[:n]]


async def _exa(query: str, n: int, lang: str) -> list[dict]:
    resp = await net.post(
        "https://api.exa.ai/search",
        headers={"x-api-key": os.environ["EXA_API_KEY"], "Accept": "application/json"},
        json_body={"query": query, "numResults": min(n, 10), "type": "auto", "contents": {"text": {"maxCharacters": 400}}},
        timeout=30,
    )
    if not resp.ok:
        raise RuntimeError(f"exa {resp.status}")
    return [{"url": r.get("url", ""), "title": r.get("title") or "", "snippet": r.get("text") or ""} for r in resp.json().get("results", [])[:n]]


async def _jina_search(query: str, n: int, lang: str) -> list[dict]:
    from urllib.parse import quote

    resp = await net.get(
        f"https://s.jina.ai/?q={quote(query)}",
        headers={"Authorization": f"Bearer {os.environ['JINA_API_KEY']}", "Accept": "application/json", "X-Respond-With": "no-content"},
        timeout=40,
    )
    if not resp.ok:
        raise RuntimeError(f"jina {resp.status}")
    return [{"url": r.get("url", ""), "title": r.get("title", ""), "snippet": r.get("description") or (r.get("content") or "")[:300]}
            for r in resp.json().get("data", [])[:n]]


async def _ddgs_pkg(query: str, n: int, lang: str) -> list[dict]:
    try:
        from ddgs import DDGS  # type: ignore
    except ImportError:
        from duckduckgo_search import DDGS  # type: ignore

    def run() -> list[dict]:
        with DDGS() as d:
            return list(d.text(query, max_results=n))

    items = await asyncio.to_thread(run)
    return [{"url": r.get("href", ""), "title": r.get("title", ""), "snippet": r.get("body", "")} for r in items]


def _ddg_unwrap(href: str) -> str:
    if href.startswith("//"):
        href = "https:" + href
    p = urlparse(href)
    if "duckduckgo.com" in p.netloc and p.path.startswith("/l/"):
        q = parse_qs(p.query).get("uddg")
        if q:
            return unquote(q[0])
    return href


async def _ddg_html(query: str, n: int, lang: str) -> list[dict]:
    resp = await net.post("https://html.duckduckgo.com/html/", form={"q": query, "kl": lang or "wt-wt"}, timeout=20)
    if not resp.ok:
        raise RuntimeError(f"duckduckgo {resp.status}")
    html = resp.text
    results: list[dict] = []
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for res in soup.select("div.result"):
            a = res.select_one("a.result__a")
            if not a:
                continue
            sn = res.select_one(".result__snippet")
            results.append({"url": _ddg_unwrap(a.get("href", "")), "title": a.get_text(" ", strip=True), "snippet": sn.get_text(" ", strip=True) if sn else ""})
    except ImportError:
        for m in re.finditer(r'class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>', html, re.S):
            results.append({"url": _ddg_unwrap(m.group(1)), "title": re.sub(r"<[^>]+>", "", m.group(2)), "snippet": ""})
    results = [r for r in results if r["url"].startswith("http") and "duckduckgo.com/y.js" not in r["url"]]
    if not results and "anomaly" in html.lower():
        raise RuntimeError("duckduckgo bot yoxlaması (çox sorğu) — SearXNG/Brave/Tavily açarı əlavə edin")
    return results[:n]


def _backends() -> list[tuple[str, object]]:
    b: list[tuple[str, object]] = []
    if os.environ.get("SEARXNG_URL"):
        b.append(("searxng", _searxng))
    if os.environ.get("TAVILY_API_KEY"):
        b.append(("tavily", _tavily))
    if os.environ.get("EXA_API_KEY"):
        b.append(("exa", _exa))
    if os.environ.get("BRAVE_API_KEY"):
        b.append(("brave", _brave))
    if os.environ.get("JINA_API_KEY"):
        b.append(("jina", _jina_search))
    try:
        import ddgs  # noqa: F401

        b.append(("ddgs", _ddgs_pkg))
    except ImportError:
        try:
            import duckduckgo_search  # noqa: F401

            b.append(("ddgs", _ddgs_pkg))
        except ImportError:
            pass
    b.append(("duckduckgo", _ddg_html))
    return b


async def web_search(query: str, num: int = 8, lang: str = "") -> ToolResult:
    errors = []
    for name, fn in _backends():
        try:
            results = await fn(query, int(num or 8), lang)  # type: ignore[operator]
            if results:
                return _format_results(results, name)
            errors.append(f"{name}: boş")
        except Exception as e:
            errors.append(f"{name}: {e}")
    return ToolResult("Axtarış nəticə vermədi. " + "; ".join(errors), ok=False)


# ------------------------------------------------------------------ fetch page
async def _jina_read(url: str) -> ToolResult:
    resp = await net.get(f"https://r.jina.ai/{url}", headers={"Authorization": f"Bearer {os.environ['JINA_API_KEY']}", "Accept": "text/plain"}, timeout=45)
    if not resp.ok:
        return ToolResult(f"Jina Reader: HTTP {resp.status}", ok=False)
    text = resp.text
    title = ""
    m = re.search(r"^Title:\s*(.+)$", text, re.M)
    if m:
        title = m.group(1).strip()
    body = text.split("Markdown Content:", 1)[-1].strip()[:PAGE_TEXT_LIMIT]
    if len(body) < 80:
        return ToolResult(f"{url}: Jina Reader də mətn tapmadı.", urls=[url], ok=False)
    return ToolResult(f"URL: {url}\nBaşlıq: {title}\n(Jina Reader ilə oxundu)\n\n{body}", urls=[url], titles={url: title}, page_texts={url: body})


async def _firecrawl_read(url: str) -> ToolResult:
    resp = await net.post(
        "https://api.firecrawl.dev/v1/scrape",
        headers={"Authorization": f"Bearer {os.environ['FIRECRAWL_API_KEY']}"},
        json_body={"url": url, "formats": ["markdown"], "onlyMainContent": True},
        timeout=60,
    )
    if not resp.ok:
        return ToolResult(f"Firecrawl: HTTP {resp.status}", ok=False)
    data = resp.json().get("data") or {}
    body = (data.get("markdown") or "")[:PAGE_TEXT_LIMIT]
    title = (data.get("metadata") or {}).get("title", "")
    if len(body) < 80:
        return ToolResult(f"{url}: Firecrawl də mətn tapmadı.", urls=[url], ok=False)
    return ToolResult(f"URL: {url}\nBaşlıq: {title}\n(Firecrawl ilə oxundu)\n\n{body}", urls=[url], titles={url: title}, page_texts={url: body})


async def fetch_page(url: str) -> ToolResult:
    """Səhifəni oxuyur: əvvəl birbaşa, alınmasa Jina Reader, sonra Firecrawl."""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    result = await _fetch_direct(url)
    if result.ok or "PDF" in result.text:
        return result
    for env, reader in (("JINA_API_KEY", _jina_read), ("FIRECRAWL_API_KEY", _firecrawl_read)):
        if not os.environ.get(env):
            continue
        try:
            alt = await reader(url)
            if alt.ok:
                return alt
        except net.NetworkError:
            continue
    return result


async def _fetch_direct(url: str) -> ToolResult:
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        resp = await net.get(url, headers={"Accept": "text/html,application/xhtml+xml,application/json,text/plain;q=0.9,*/*;q=0.5"}, timeout=25)
    except net.NetworkError as e:
        return ToolResult(f"Səhifə açılmadı: {e}", ok=False)
    if not resp.ok:
        return ToolResult(f"Səhifə açılmadı: HTTP {resp.status}", ok=False)
    ctype = resp.headers.get("content-type", "")
    if "pdf" in ctype:
        return ToolResult(f"{url} PDF faylıdır; mətn çıxarılması bu versiyada dəstəklənmir.", urls=[url], ok=False)
    if "html" in ctype or resp.text.lstrip().startswith("<"):
        title, text = html_to_text(resp.text)
    else:
        title, text = "", resp.text
    text = text[:PAGE_TEXT_LIMIT]
    if len(text) < 80:
        return ToolResult(f"{url}: səhifədə oxunaqlı mətn tapılmadı (JavaScript ilə yüklənir və ya bloklanıb).", urls=[url], ok=False)
    final = resp.url or url
    return ToolResult(
        f"URL: {final}\nBaşlıq: {title}\n\n{text}",
        urls=[final] if final == url else [final, url],
        titles={final: title},
        page_texts={final: text, url: text},
    )
