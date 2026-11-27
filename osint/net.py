"""Asılılıqsız asinxron HTTP qatı (stdlib urllib + asyncio.to_thread).

Bütün xarici sorğular buradan keçir: AI API-ləri də, axtarış alətləri də.
Əlavə paket tələb etmir, sistem proxy parametrlərini (HTTPS_PROXY) avtomatik götürür.
"""
from __future__ import annotations

import asyncio
import gzip
import json
import urllib.error
import urllib.parse
import urllib.request
import zlib
from dataclasses import dataclass
from typing import Any

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 OSINT-Research/0.1"
)


@dataclass
class HttpResponse:
    status: int
    headers: dict[str, str]
    body: bytes
    url: str

    @property
    def text(self) -> str:
        charset = "utf-8"
        ctype = self.headers.get("content-type", "")
        if "charset=" in ctype:
            charset = ctype.split("charset=")[-1].split(";")[0].strip() or "utf-8"
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300


class NetworkError(Exception):
    """Bağlantı səviyyəsində xəta (timeout, DNS və s.)."""


def _decode_body(raw: bytes, encoding: str) -> bytes:
    encoding = (encoding or "").lower()
    try:
        if encoding == "gzip":
            return gzip.decompress(raw)
        if encoding == "deflate":
            return zlib.decompress(raw)
    except Exception:
        return raw
    return raw


def _request_sync(
    method: str,
    url: str,
    headers: dict[str, str] | None,
    data: bytes | None,
    timeout: float,
    max_bytes: int,
) -> HttpResponse:
    hdrs = {"User-Agent": DEFAULT_UA, "Accept-Encoding": "gzip, deflate"}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(max_bytes)
            h = {k.lower(): v for k, v in resp.headers.items()}
            return HttpResponse(resp.status, h, _decode_body(raw, h.get("content-encoding", "")), resp.geturl())
    except urllib.error.HTTPError as e:
        raw = b""
        try:
            raw = e.read(max_bytes)
        except Exception:
            pass
        h = {k.lower(): v for k, v in (e.headers.items() if e.headers else [])}
        return HttpResponse(e.code, h, _decode_body(raw, h.get("content-encoding", "")), url)
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NetworkError(f"{type(e).__name__}: {e}") from e


async def request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    json_body: Any = None,
    form: dict[str, Any] | None = None,
    timeout: float = 30.0,
    max_bytes: int = 3_000_000,
) -> HttpResponse:
    if params:
        sep = "&" if "?" in url else "?"
        url = url + sep + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    data = None
    headers = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("utf-8")
        headers.setdefault("Content-Type", "application/x-www-form-urlencoded")
    return await asyncio.to_thread(_request_sync, method, url, headers, data, timeout, max_bytes)


async def get(url: str, **kw: Any) -> HttpResponse:
    return await request("GET", url, **kw)


async def post(url: str, **kw: Any) -> HttpResponse:
    return await request("POST", url, **kw)
