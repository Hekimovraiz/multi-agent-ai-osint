"""Veb-interfeys: python -m osint web  →  http://127.0.0.1:8765

Yalnız stdlib (http.server) istifadə edir, əlavə paket tələb etmir.
Server yalnız bu kompüterdən (127.0.0.1) əlçatandır.

API:
  GET  /api/status                 provayderlər, rejimlər, gedən iş
  GET  /api/runs                   araşdırmalar siyahısı
  GET  /api/runs/<id>              araşdırma: tapşırıqlar, faktlar
  GET  /api/runs/<id>/report       hesabat (markdown mətni)
  GET  /api/runs/<id>/download?fmt=md|json
  POST /api/research               {"topic", "mode", "lang", "sensitive"}
  POST /api/sync                   işlək modelləri yenidən tap
  GET  /api/jobs/<id>?since=N      canlı hadisələr
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import json
import os
import threading
import time
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import Settings, load_env, load_yaml
from .kb.store import KnowledgeBase
from .providers.registry import build_providers, parse_providers

STATIC = Path(__file__).resolve().parent / "webui"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
MIN_PASSWORD_LEN = 12

# Server-wide access settings, filled in by serve().
ACCESS: dict[str, Any] = {"password": "", "public": False}
LOG_FILE = Path(__file__).resolve().parent.parent / "logs" / "web.log"


def wlog(msg: str) -> None:
    """Log faylına yazır və dərhal bağlayır (fayl kilidlənmir)."""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass
MAX_EVENTS = 5000


class Job:
    def __init__(self, kind: str, params: dict[str, Any]):
        self.id = uuid.uuid4().hex[:10]
        self.kind = kind
        self.params = params
        self.events: list[dict[str, Any]] = []
        self.status = "running"
        self.result: dict[str, Any] | None = None
        self.run_id: int | None = None
        self.started = time.time()
        self._lock = threading.Lock()

    def add(self, actor: str, kind: str, detail: Any = "") -> None:
        if kind == "run_started":
            self.run_id = int(detail)
        with self._lock:
            if len(self.events) < MAX_EVENTS:
                self.events.append({"i": len(self.events), "t": round(time.time() - self.started, 1), "actor": actor, "kind": kind, "detail": detail})

    def snapshot(self, since: int) -> dict[str, Any]:
        with self._lock:
            events = self.events[since:]
        return {"id": self.id, "kind": self.kind, "params": self.params, "status": self.status, "run_id": self.run_id,
                "result": self.result, "elapsed": round(time.time() - self.started, 1), "events": events, "next": since + len(events)}


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, Job] = {}
        self.current: Job | None = None
        self._lock = threading.Lock()

    def busy(self) -> bool:
        return self.current is not None and self.current.status == "running"

    def start(self, kind: str, params: dict[str, Any]) -> Job:
        with self._lock:
            if self.busy():
                raise RuntimeError("Another job is running. Wait for it to finish.")
            job = Job(kind, params)
            self.jobs[job.id] = job
            self.current = job
        target = self._research if kind == "research" else self._sync
        threading.Thread(target=target, args=(job,), daemon=True).start()
        return job

    def _research(self, job: Job) -> None:
        from .orchestrator import Orchestrator

        try:
            load_env()
            p = job.params
            settings = Settings.load(p.get("mode") or None)
            if p.get("lang"):
                settings.report_language = p["lang"]
            providers = build_providers(parse_providers(load_yaml("providers.yaml")))
            if not providers:
                raise RuntimeError("No provider is active. Add at least one API key to the .env file.")
            job.add("system", "providers", sorted(providers))
            kb = KnowledgeBase(settings.db_path)
            orch = Orchestrator(settings, providers, kb, sensitive=bool(p.get("sensitive")), on_event=job.add)
            result = asyncio.run(orch.research(p["topic"]))
            job.run_id = result.run_id
            job.result = {"status": result.status, "run_id": result.run_id, "message": result.message,
                          "report": str(result.report_path) if result.report_path else "", "stats": result.stats}
            job.status = "done" if result.status == "done" else result.status
            wlog(f"Araşdırma bitdi: run #{result.run_id}, {result.status}")
        except Exception as e:  # interfeys xətanı göstərməlidir, server dayanmamalıdır
            job.result = {"message": f"{type(e).__name__}: {e}"}
            job.status = "error"
            wlog(f"Araşdırma xətası: {type(e).__name__}: {e}")

    def _sync(self, job: Job) -> None:
        from .sync import sync

        try:
            load_env()
            asyncio.run(sync(printer=lambda line: job.add("sync", "line", line)))
            job.status = "done"
            job.result = {"message": "Model list updated."}
        except Exception as e:
            job.result = {"message": f"{type(e).__name__}: {e}"}
            job.status = "error"


JOBS = JobManager()


def _kb() -> KnowledgeBase:
    return KnowledgeBase(Settings.load().db_path)


def api_status() -> dict[str, Any]:
    load_env()
    specs = parse_providers(load_yaml("providers.yaml"))
    providers = []
    for s in specs:
        providers.append({
            "id": s.id, "enabled": s.enabled, "active": s.enabled and s.has_credentials, "key_env": s.api_key_env,
            "adapter": s.adapter, "trains_on_data": any(m.trains_on_data for m in s.models),
            "models": [{"name": m.name, "tier": m.tier, "rpm": m.rpm, "rpd": m.rpd} for m in s.models],
        })
    settings = load_yaml("settings.yaml")
    from .tools import build_toolbox

    tools = [{"name": t.name, "description": t.description} for t in build_toolbox().tools.values()]
    return {"providers": [p for p in providers if p["id"] != "demo"], "modes": settings.get("modes", {}),
            "default_mode": settings.get("default_mode", "standard"), "report_language": settings.get("report_language", "az"),
            "tools": tools, "job": JOBS.current.snapshot(10**9) if JOBS.current else None}


def api_runs() -> list[dict[str, Any]]:
    kb = _kb()
    try:
        out = []
        for r in kb.list_runs(100):
            meta = kb.run(r["id"])["meta"]
            out.append({**r, "facts": kb.fact_count(r["id"]), "target_kind": meta.get("target_kind", ""),
                        "mode": meta.get("mode", ""), "has_report": bool(meta.get("report"))})
        return out
    finally:
        kb.close()


def api_run(run_id: int) -> dict[str, Any]:
    kb = _kb()
    try:
        run = kb.run(run_id)
        clusters = []
        for c in kb.clusters(run_id):
            clusters.append({k: c[k] for k in ("id", "statement", "room", "grade", "credibility", "rating", "verdict", "verdict_note", "sources", "domains", "models")}
                            | {"quote": next((f["quote"] for f in c["facts"] if f["quote"]), ""),
                               "quote_verified": any(f["quote_verified"] for f in c["facts"])})
        tasks = [{k: t[k] for k in ("id", "room", "objective", "depth", "origin", "status", "model", "new_facts", "summary")} for t in kb.tasks(run_id)]
        return {"run": run, "tasks": tasks, "facts": clusters, "counts": kb.task_counts(run_id)}
    finally:
        kb.close()


def report_path(run_id: int) -> Path | None:
    kb = _kb()
    try:
        p = kb.run(run_id)["meta"].get("report")
    finally:
        kb.close()
    return Path(p) if p and Path(p).exists() else None


class Handler(BaseHTTPRequestHandler):
    server_version = "OSINT/0.2"

    def log_message(self, fmt: str, *args: Any) -> None:  # konsolu səs-küydən qoru
        pass

    def _authorized(self) -> bool:
        """HTTP Basic Auth. Only the password is checked; any user name is accepted."""
        password = ACCESS["password"]
        if not password:
            return True
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            _, _, given = base64.b64decode(header[6:].strip()).decode("utf-8").partition(":")
        except Exception:
            return False
        return hmac.compare_digest(given.encode("utf-8"), password.encode("utf-8"))

    def _deny(self) -> None:
        body = b"Password required."
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Multi-Agent AI OSINT", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data: Any, code: int = 200) -> None:
        self._send(code, json.dumps(data, ensure_ascii=False, default=str).encode("utf-8"), "application/json; charset=utf-8")

    def _err(self, code: int, msg: str) -> None:
        self._json({"error": msg}, code)

    def do_GET(self) -> None:
        u = urlparse(self.path)
        parts = [p for p in u.path.split("/") if p]
        q = parse_qs(u.query)
        if parts == ["healthz"]:  # used by Render's health check; reveals nothing
            return self._send(200, b"ok", "text/plain; charset=utf-8")
        if not self._authorized():
            return self._deny()
        try:
            if not parts or parts == ["index.html"]:
                return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
            if parts[0] != "api":
                return self._err(404, "not found")
            if parts[1:] == ["status"]:
                return self._json(api_status())
            if parts[1:] == ["runs"]:
                return self._json(api_runs())
            if len(parts) >= 3 and parts[1] == "runs":
                rid = int(parts[2])
                if len(parts) == 3:
                    return self._json(api_run(rid))
                path = report_path(rid)
                if parts[3] == "report":
                    return self._json({"markdown": path.read_text(encoding="utf-8") if path else ""})
                if parts[3] == "download":
                    if not path:
                        return self._err(404, "no report")
                    fmt = (q.get("fmt") or ["md"])[0]
                    f = path if fmt == "md" else path.with_suffix(".json")
                    ctype = "text/markdown; charset=utf-8" if fmt == "md" else "application/json; charset=utf-8"
                    return self._send(200, f.read_bytes(), ctype, {"Content-Disposition": f'attachment; filename="{f.name}"'})
            if len(parts) == 3 and parts[1] == "jobs":
                job = JOBS.current if parts[2] == "current" else JOBS.jobs.get(parts[2])
                if not job:
                    return self._json(None)
                return self._json(job.snapshot(int((q.get("since") or ["0"])[0])))
            return self._err(404, "not found")
        except KeyError as e:
            return self._err(404, str(e))
        except Exception as e:
            return self._err(500, f"{type(e).__name__}: {e}")

    def do_POST(self) -> None:
        parts = [p for p in urlparse(self.path).path.split("/") if p]
        if not self._authorized():
            return self._deny()
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            return self._err(415, "JSON expected")
        try:
            length = min(int(self.headers.get("Content-Length") or 0), 100_000)
            body = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            return self._err(400, "invalid JSON")
        try:
            if parts == ["api", "research"]:
                topic = str(body.get("topic", "")).strip()
                if len(topic) < 3:
                    return self._err(400, "The topic must be at least 3 characters.")
                params = {"topic": topic[:500], "mode": body.get("mode") if body.get("mode") in ("quick", "standard", "deep") else "quick",
                          "lang": str(body.get("lang") or "")[:5], "sensitive": bool(body.get("sensitive"))}
                return self._json(JOBS.start("research", params).snapshot(0))
            if parts == ["api", "shutdown"] and not ACCESS["public"]:
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return
            if parts == ["api", "sync"]:
                return self._json(JOBS.start("sync", {}).snapshot(0))
            return self._err(404, "not found")
        except RuntimeError as e:
            return self._err(409, str(e))


def _stop_old_server(port: int) -> bool:
    """Portu köhnə OSINT serveri tutubsa, onu dayandırmağı xahiş edir."""
    import urllib.request

    url = f"http://127.0.0.1:{port}/api/shutdown"
    req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=3).read()
    except Exception:
        return False
    time.sleep(1.5)
    return True


def serve(port: int = 8765, open_browser: bool = True, host: str = "127.0.0.1") -> None:
    """Start the web interface.

    Local use (default): binds 127.0.0.1, no password needed.
    Hosting (e.g. Render): bind 0.0.0.0; OSINT_PASSWORD must then be set, so the
    research tool and the API keys behind it are never open to the whole internet.
    """
    load_env()
    public = host not in LOCAL_HOSTS
    password = os.environ.get("OSINT_PASSWORD", "").strip()
    if public and len(password) < MIN_PASSWORD_LEN:
        wlog(f"XƏTA / ERROR: serving on {host} requires OSINT_PASSWORD with at least {MIN_PASSWORD_LEN} characters.")
        raise SystemExit(2)
    ACCESS.update(password=password, public=public)

    httpd = None
    for attempt in range(3):
        try:
            httpd = ThreadingHTTPServer((host, port), Handler)
            break
        except OSError:
            if not public and attempt == 0 and _stop_old_server(port):
                wlog("Köhnə server dayandırıldı, yenisi başladılır...")
                continue
            if attempt < 2:
                time.sleep(1.5)
                continue
            wlog(f"XƏTA: {port} portu başqa proqram tərəfindən tutulub. Açıq qalmış köhnə OSINT pəncərəsini bağlayın "
                 f"və ya başqa port seçin: python -m osint web --port 8766")
            raise SystemExit(1)

    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{port}/"
    wlog(f"Multi-Agent AI OSINT interfeysi işləyir: {url}" + (" (parol qorunur / password protected)" if password else ""))
    if os.environ.get("OSINT_AUTO_SYNC", "").strip() in ("1", "true", "yes"):
        try:
            JOBS.start("sync", {})
            wlog("İşlək modellər axtarılır (OSINT_AUTO_SYNC)...")
        except RuntimeError:
            pass
    if open_browser and not public:
        print("Dayandırmaq üçün bu pəncərəni bağlayın və ya Ctrl+C basın.", flush=True)
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
        wlog("Server dayandı.")
