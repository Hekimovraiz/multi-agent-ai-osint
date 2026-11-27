"""Mətn köməkçiləri: model cavabından JSON çıxarma, normallaşdırma, oxşarlıq, hash."""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from typing import Any
from urllib.parse import urlparse


def extract_json(text: str) -> Any:
    """Model cavabından JSON obyektini tolerant şəkildə çıxarır.

    Modellər çox vaxt JSON-u ```json bloklarına salır, əvvəlinə/sonuna mətn
    əlavə edir və ya <think> bölmələri yazır. Bu funksiya bunların hamısını təmizləyir.
    """
    if not text:
        raise ValueError("boş cavab")
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL | re.IGNORECASE).strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, flags=re.DOTALL)
    candidates = []
    if fence:
        candidates.append(fence.group(1).strip())
    candidates.append(text)
    for cand in candidates:
        try:
            return json.loads(cand)
        except Exception:
            pass
        start_positions = [i for i, ch in enumerate(cand) if ch in "{["]
        for start in start_positions[:5]:
            obj = _scan_balanced(cand, start)
            if obj is None:
                continue
            for attempt in (obj, _repair(obj)):
                try:
                    return json.loads(attempt)
                except Exception:
                    continue
    raise ValueError("JSON tapılmadı")


def _scan_balanced(s: str, start: int) -> str | None:
    open_ch = s[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(s)):
        ch = s[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return s[start : i + 1]
    return None


def _repair(s: str) -> str:
    s = re.sub(r",\s*([}\]])", r"\1", s)  # sonda artıq vergül
    return s


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "").lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def fingerprint(*parts: str) -> str:
    joined = "||".join(normalize(p) for p in parts)
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()


def stable_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()


def tokens(text: str) -> set[str]:
    return {t for t in normalize(text).split() if len(t) > 2}


def jaccard(a: str, b: str) -> float:
    ta, tb = tokens(a), tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def domain_of(url: str) -> str:
    try:
        host = urlparse(url).netloc.lower()
    except Exception:
        return ""
    host = host.split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


def normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    try:
        p = urlparse(url)
    except Exception:
        return url
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    path = p.path.rstrip("/") or "/"
    query = p.query
    # izləmə parametrlərini sil
    if query:
        kept = [kv for kv in query.split("&") if not kv.lower().startswith(("utm_", "fbclid", "gclid", "ref="))]
        query = "&".join(kept)
    return f"{host}{path}" + (f"?{query}" if query else "")


def truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n...[{len(text) - limit} simvol kəsildi]"


def quote_in_text(quote: str, text: str, threshold: float = 0.8) -> bool:
    """Sitatın mənbə mətnində olub-olmadığını yoxlayır (dəqiq və ya qeyri-dəqiq)."""
    if not quote or not text:
        return False
    nq, nt = normalize(quote), normalize(text)
    if len(nq) < 8:
        return False
    if nq in nt:
        return True
    qt = nq.split()
    if len(qt) < 4:
        return False
    # sürüşən pəncərə ilə söz üst-üstə düşməsi
    tt = nt.split()
    win = len(qt)
    qset = set(qt)
    best = 0.0
    step = max(1, win // 3)
    for i in range(0, max(1, len(tt) - win + 1), step):
        chunk = set(tt[i : i + win])
        score = len(qset & chunk) / len(qset)
        if score > best:
            best = score
            if best >= threshold:
                return True
    return False
