"""Ixtisaslaşmış açıq mənbələr (hamısı pulsuz, əksəriyyəti açarsız).

  wikipedia_search / wikipedia_page  - istənilən dildə Vikipediya
  news_search                        - GDELT: dünya xəbərləri, 100+ dil
  github_search                      - açıq kod repoları
  wayback                            - Internet Archive: saytın keçmiş versiyaları
  rdap                               - domen/IP qeydiyyat məlumatı (WHOIS-in müasir forması)
  dns_lookup                         - DNS qeydləri (Cloudflare DoH)
  cert_search                        - Certificate Transparency: subdomenlər (crt.sh)
"""
from __future__ import annotations

import ipaddress
import os
import re
from urllib.parse import quote

from .. import net
from .base import ToolResult


# ---------------------------------------------------------------- Wikipedia
async def wikipedia_search(query: str, lang: str = "en") -> ToolResult:
    lang = (lang or "en").strip().lower()[:5]
    api = f"https://{lang}.wikipedia.org/w/api.php"
    resp = await net.get(api, params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 8}, timeout=20)
    if not resp.ok:
        return ToolResult(f"Wikipedia xətası {resp.status}", ok=False)
    hits = resp.json().get("query", {}).get("search", [])
    if not hits:
        return ToolResult("Wikipedia-da nəticə yoxdur.")
    lines, urls, titles = [], [], {}
    for h in hits:
        url = f"https://{lang}.wikipedia.org/wiki/{quote(h['title'].replace(' ', '_'))}"
        snippet = re.sub(r"<[^>]+>", "", h.get("snippet", ""))
        lines.append(f"- {h['title']}\n  URL: {url}\n  {snippet}")
        urls.append(url)
        titles[url] = h["title"]
    return ToolResult("\n".join(lines), urls=urls, titles=titles)


async def wikipedia_page(title: str, lang: str = "en") -> ToolResult:
    lang = (lang or "en").strip().lower()[:5]
    api = f"https://{lang}.wikipedia.org/w/api.php"
    resp = await net.get(
        api,
        params={"action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1, "titles": title, "format": "json"},
        timeout=25,
    )
    if not resp.ok:
        return ToolResult(f"Wikipedia xətası {resp.status}", ok=False)
    pages = resp.json().get("query", {}).get("pages", {})
    for page in pages.values():
        if "missing" in page:
            continue
        text = page.get("extract", "")[:30000]
        url = f"https://{lang}.wikipedia.org/wiki/{quote(page['title'].replace(' ', '_'))}"
        return ToolResult(f"URL: {url}\nBaşlıq: {page['title']}\n\n{text}", urls=[url], titles={url: page["title"]}, page_texts={url: text})
    return ToolResult(f"'{title}' səhifəsi tapılmadı.", ok=False)


# --------------------------------------------------------------------- GDELT
async def news_search(query: str, timespan: str = "3m") -> ToolResult:
    q = query if len(query.split()) > 1 or '"' in query else query
    resp = await net.get(
        "https://api.gdeltproject.org/api/v2/doc/doc",
        params={"query": q, "mode": "artlist", "format": "json", "maxrecords": 15, "timespan": timespan or "3m", "sort": "datedesc"},
        timeout=30,
    )
    if not resp.ok:
        return ToolResult(f"GDELT xətası {resp.status}: {resp.text[:150]}", ok=False)
    try:
        arts = resp.json().get("articles", [])
    except Exception:
        return ToolResult(f"GDELT cavabı: {resp.text[:200]}", ok=False)
    if not arts:
        return ToolResult("Xəbər tapılmadı (GDELT). Daha qısa/ingiliscə sorğu sınayın.")
    lines, urls, titles = [], [], {}
    for a in arts:
        url = a.get("url", "")
        d = a.get("seendate", "")
        d = f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else d
        lines.append(f"- [{d}] {a.get('title', '')} ({a.get('domain', '')}, dil: {a.get('language', '')})\n  URL: {url}")
        urls.append(url)
        titles[url] = a.get("title", "")
    return ToolResult("\n".join(lines), urls=urls, titles=titles)


# -------------------------------------------------------------------- GitHub
async def github_search(query: str, kind: str = "repositories") -> ToolResult:
    kind = kind if kind in ("repositories", "users", "issues") else "repositories"
    headers = {"Accept": "application/vnd.github+json"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {os.environ['GITHUB_TOKEN']}"
    resp = await net.get(f"https://api.github.com/search/{kind}", params={"q": query, "per_page": 10}, headers=headers, timeout=20)
    if not resp.ok:
        return ToolResult(f"GitHub xətası {resp.status}", ok=False)
    items = resp.json().get("items", [])
    lines, urls = [], []
    for it in items:
        url = it.get("html_url", "")
        desc = it.get("description") or it.get("title") or ""
        extra = f"★{it.get('stargazers_count')}" if "stargazers_count" in it else ""
        lines.append(f"- {it.get('full_name') or it.get('login') or it.get('title')} {extra}\n  URL: {url}\n  {desc}")
        urls.append(url)
    return ToolResult("\n".join(lines) or "Nəticə yoxdur.", urls=urls)


# ------------------------------------------------------------------- Wayback
async def wayback(url: str) -> ToolResult:
    target = re.sub(r"^https?://", "", url.strip())
    cdx = "https://web.archive.org/cdx/search/cdx"
    first = await net.get(cdx, params={"url": target, "output": "json", "limit": 1, "fl": "timestamp,original,statuscode"}, timeout=30)
    last = await net.get(cdx, params={"url": target, "output": "json", "limit": -1, "fl": "timestamp,original,statuscode"}, timeout=30)
    out, urls = [], []
    for label, resp in (("İlk arxiv", first), ("Son arxiv", last)):
        if not resp.ok:
            continue
        try:
            rows = resp.json()
        except Exception:
            continue
        if len(rows) > 1:
            ts, orig, code = rows[1][0], rows[1][1], rows[1][2]
            snap = f"https://web.archive.org/web/{ts}/{orig}"
            out.append(f"{label}: {ts[:4]}-{ts[4:6]}-{ts[6:8]} (HTTP {code}) → {snap}")
            urls.append(snap)
    if not out:
        return ToolResult(f"{target} üçün arxiv tapılmadı.")
    out.append("Snapshot-u oxumaq üçün fetch_page ilə həmin URL-i açın.")
    return ToolResult("\n".join(out), urls=urls + [f"https://web.archive.org/web/*/{target}"])


# ---------------------------------------------------------------------- RDAP
def _is_ip(s: str) -> bool:
    try:
        ipaddress.ip_address(s)
        return True
    except ValueError:
        return False


async def rdap(target: str) -> ToolResult:
    target = re.sub(r"^https?://", "", target.strip()).split("/")[0]
    kind = "ip" if _is_ip(target) else "domain"
    url = f"https://rdap.org/{kind}/{target}"
    resp = await net.get(url, headers={"Accept": "application/rdap+json"}, timeout=25)
    if not resp.ok:
        return ToolResult(f"RDAP: {target} üçün məlumat yoxdur (HTTP {resp.status}). Bəzi ccTLD-lər (.az daxil) RDAP dəstəkləmir.", urls=[url], ok=False)
    d = resp.json()
    lines = [f"RDAP ({kind}): {target}"]
    if kind == "domain":
        for ev in d.get("events", []):
            lines.append(f"  {ev.get('eventAction')}: {ev.get('eventDate')}")
        lines.append("  status: " + ", ".join(d.get("status", [])))
        ns = [n.get("ldhName", "") for n in d.get("nameservers", [])]
        if ns:
            lines.append("  nameservers: " + ", ".join(ns))
    else:
        lines.append(f"  şəbəkə: {d.get('name')} {d.get('startAddress')} - {d.get('endAddress')}, ölkə: {d.get('country')}")
    for ent in d.get("entities", [])[:6]:
        roles = ",".join(ent.get("roles", []))
        name = ""
        for item in (ent.get("vcardArray") or [None, []])[1]:
            if item and item[0] in ("fn", "org"):
                name = item[3]
                break
        if roles in ("registrar", "registrant", "abuse") or "registrar" in roles or "registrant" in roles:
            lines.append(f"  {roles}: {name or '(gizli)'}")
    return ToolResult("\n".join(lines), urls=[url])


# ----------------------------------------------------------------------- DNS
async def dns_lookup(name: str, record_type: str = "A") -> ToolResult:
    name = re.sub(r"^https?://", "", name.strip()).split("/")[0]
    types = [t.strip().upper() for t in (record_type or "A").replace(";", ",").split(",") if t.strip()][:6]
    lines, urls = [], []
    for t in types:
        url = f"https://cloudflare-dns.com/dns-query?name={quote(name)}&type={t}"
        resp = await net.get(url, headers={"Accept": "application/dns-json"}, timeout=15)
        urls.append(url)
        if not resp.ok:
            lines.append(f"{t}: xəta {resp.status}")
            continue
        answers = resp.json().get("Answer", [])
        vals = [a.get("data", "") for a in answers]
        lines.append(f"{t}: " + (", ".join(vals) if vals else "(qeyd yoxdur)"))
    return ToolResult(f"DNS {name}\n" + "\n".join(lines), urls=urls[:1])


# ------------------------------------------------------------ Cert Transparency
async def cert_search(domain: str) -> ToolResult:
    domain = re.sub(r"^https?://", "", domain.strip()).split("/")[0].lstrip("*.")
    url = f"https://crt.sh/?q=%25.{quote(domain)}&output=json"
    resp = await net.get(url, timeout=60)
    if not resp.ok:
        return ToolResult(f"crt.sh xətası {resp.status} (server tez-tez yüklənir, sonra təkrar edin)", ok=False)
    try:
        rows = resp.json()
    except Exception:
        return ToolResult("crt.sh cavabı oxunmadı", ok=False)
    names: set[str] = set()
    issuers: dict[str, int] = {}
    first = None
    for r in rows:
        for n in str(r.get("name_value", "")).splitlines():
            n = n.strip().lower().lstrip("*.")
            if n.endswith(domain):
                names.add(n)
        iss = str(r.get("issuer_name", ""))
        m = re.search(r"O=([^,]+)", iss)
        if m:
            issuers[m.group(1)] = issuers.get(m.group(1), 0) + 1
        nb = r.get("not_before")
        if nb and (first is None or nb < first):
            first = nb
    sub = sorted(names)
    text = (
        f"crt.sh: {domain} üçün {len(rows)} sertifikat, {len(sub)} unikal ad.\n"
        f"İlk sertifikat: {first}\n"
        f"Sertifikat verənlər: {', '.join(f'{k} ({v})' for k, v in sorted(issuers.items(), key=lambda x: -x[1])[:5])}\n"
        f"Adlar (ilk 80): {', '.join(sub[:80])}"
    )
    return ToolResult(text, urls=[f"https://crt.sh/?q=%25.{domain}"])
