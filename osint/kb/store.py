"""Ortaq Knowledge Base (SQLite).

Agentlər bir-biri ilə birbaşa danışmır: hamısı bu "ortaq dəftərə" yazır və
buradan oxuyur (blackboard pattern). Burada saxlanılır:

  runs      - araşdırmalar
  tasks     - "otaqlar"/tapşırıqlar lövhəsi (növbə, status, kim etdi)
  clusters  - eyni mənalı faktların qrupu (dublikatların birləşdirilməsi)
  facts     - hər fakt + mənbə URL + sitat + hansı model tapdı
  sources   - mənbələr və onların etibarlılıq dərəcəsi
  visited   - artıq edilmiş axtarışlar və açılmış URL-lər (təkrarın qarşısı)
  cache     - LLM və alət cavablarının keşi
  events    - audit jurnalı
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from ..textutil import domain_of, fingerprint, jaccard, normalize, normalize_url
from . import reliability

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic TEXT NOT NULL,
    created REAL NOT NULL,
    finished REAL,
    status TEXT NOT NULL DEFAULT 'running',
    meta TEXT
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    room TEXT NOT NULL,
    objective TEXT NOT NULL,
    depth INTEGER NOT NULL DEFAULT 0,
    parent_id INTEGER,
    origin TEXT NOT NULL DEFAULT 'plan',
    status TEXT NOT NULL DEFAULT 'pending',
    fp TEXT NOT NULL,
    model TEXT,
    new_facts INTEGER DEFAULT 0,
    summary TEXT,
    created REAL NOT NULL,
    started REAL,
    finished REAL,
    UNIQUE(run_id, fp)
);
CREATE TABLE IF NOT EXISTS clusters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    statement TEXT NOT NULL,
    room TEXT,
    verdict TEXT,
    verdict_note TEXT,
    grade TEXT DEFAULT 'F',
    credibility INTEGER DEFAULT 6,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    cluster_id INTEGER NOT NULL,
    task_id INTEGER,
    statement TEXT NOT NULL,
    norm_fp TEXT NOT NULL,
    source_url TEXT,
    source_key TEXT,
    quote TEXT,
    quote_verified INTEGER DEFAULT 0,
    model TEXT,
    created REAL NOT NULL,
    UNIQUE(run_id, norm_fp, source_key)
);
CREATE TABLE IF NOT EXISTS sources (
    key TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    domain TEXT,
    title TEXT,
    grade TEXT,
    first_seen REAL
);
CREATE TABLE IF NOT EXISTS visited (
    run_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    key TEXT NOT NULL,
    actor TEXT,
    ts REAL NOT NULL,
    PRIMARY KEY (run_id, kind, key)
);
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    created REAL NOT NULL,
    expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    ts REAL NOT NULL,
    actor TEXT,
    kind TEXT,
    detail TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_run_status ON tasks(run_id, status);
CREATE INDEX IF NOT EXISTS idx_facts_run ON facts(run_id);
CREATE INDEX IF NOT EXISTS idx_clusters_run ON clusters(run_id);
"""

TASK_DUP_THRESHOLD = 0.75
FACT_DUP_THRESHOLD = 0.72


class KnowledgeBase:
    def __init__(self, path: str | Path):
        path = str(path)
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)

    # ------------------------------------------------------------------ util
    def _q(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, args).fetchall()

    def _x(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ runs
    def create_run(self, topic: str, meta: dict[str, Any] | None = None) -> int:
        cur = self._x("INSERT INTO runs(topic, created, meta) VALUES (?,?,?)", (topic, time.time(), json.dumps(meta or {}, ensure_ascii=False)))
        return int(cur.lastrowid)

    def update_run_meta(self, run_id: int, **updates: Any) -> None:
        meta = self.run(run_id)["meta"]
        meta.update(updates)
        self._x("UPDATE runs SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), run_id))

    def finish_run(self, run_id: int, status: str = "done") -> None:
        self._x("UPDATE runs SET status=?, finished=? WHERE id=?", (status, time.time(), run_id))

    def run(self, run_id: int) -> dict[str, Any]:
        rows = self._q("SELECT * FROM runs WHERE id=?", (run_id,))
        if not rows:
            raise KeyError(f"run {run_id} yoxdur")
        r = dict(rows[0])
        r["meta"] = json.loads(r["meta"] or "{}")
        return r

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        return [dict(r) for r in self._q("SELECT id, topic, status, created, finished FROM runs ORDER BY id DESC LIMIT ?", (limit,))]

    def log(self, run_id: int | None, actor: str, kind: str, detail: Any = "") -> None:
        if not isinstance(detail, str):
            detail = json.dumps(detail, ensure_ascii=False, default=str)
        self._x("INSERT INTO events(run_id, ts, actor, kind, detail) VALUES (?,?,?,?,?)", (run_id, time.time(), actor, kind, detail[:4000]))

    # ----------------------------------------------------------------- tasks
    def add_task(
        self,
        run_id: int,
        room: str,
        objective: str,
        depth: int = 0,
        parent_id: int | None = None,
        origin: str = "plan",
    ) -> int | None:
        """Tapşırıq əlavə edir. Dublikat və ya çox oxşar tapşırıq varsa None qaytarır."""
        objective = objective.strip()
        if not objective:
            return None
        fp = fingerprint(objective)
        for row in self._q("SELECT objective FROM tasks WHERE run_id=?", (run_id,)):
            if jaccard(row["objective"], objective) >= TASK_DUP_THRESHOLD:
                return None
        try:
            cur = self._x(
                "INSERT INTO tasks(run_id, room, objective, depth, parent_id, origin, fp, created) VALUES (?,?,?,?,?,?,?,?)",
                (run_id, room.strip() or "general", objective, depth, parent_id, origin, fp, time.time()),
            )
        except sqlite3.IntegrityError:
            return None
        return int(cur.lastrowid)

    def claim_task(self, run_id: int, model_hint: str = "") -> dict[str, Any] | None:
        """Növbədəki ilk tapşırığı atomik şəkildə götürür (iki agent eyni otağa girməsin)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM tasks WHERE run_id=? AND status='pending' ORDER BY depth ASC, id ASC LIMIT 1", (run_id,)
            ).fetchall()
            if not rows:
                return None
            task = dict(rows[0])
            self._conn.execute("UPDATE tasks SET status='running', started=?, model=? WHERE id=?", (time.time(), model_hint, task["id"]))
            task["status"] = "running"
            return task

    def complete_task(self, task_id: int, status: str, summary: str = "", model: str = "", new_facts: int = 0) -> None:
        self._x(
            "UPDATE tasks SET status=?, summary=?, model=COALESCE(NULLIF(?, ''), model), new_facts=?, finished=? WHERE id=?",
            (status, summary[:2000], model, new_facts, time.time(), task_id),
        )

    def skip_pending(self, run_id: int, reason: str = "") -> int:
        cur = self._x("UPDATE tasks SET status='skipped', summary=? WHERE run_id=? AND status='pending'", (reason, run_id))
        return cur.rowcount

    def task_counts(self, run_id: int) -> dict[str, int]:
        rows = self._q("SELECT status, COUNT(*) c FROM tasks WHERE run_id=? GROUP BY status", (run_id,))
        return {r["status"]: r["c"] for r in rows}

    def tasks(self, run_id: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self._q("SELECT * FROM tasks WHERE run_id=? ORDER BY id", (run_id,))]

    def room_recent_yield(self, run_id: int, room: str, window: int) -> list[int]:
        rows = self._q(
            "SELECT new_facts FROM tasks WHERE run_id=? AND room=? AND status='done' ORDER BY finished DESC LIMIT ?",
            (run_id, room, window),
        )
        return [r["new_facts"] for r in rows]

    # --------------------------------------------------------------- visited
    def mark_visited(self, run_id: int, kind: str, key: str, actor: str = "") -> bool:
        """True qaytarırsa, bu axtarış/URL yenidir. False - başqa agent artıq edib."""
        try:
            self._x("INSERT INTO visited(run_id, kind, key, actor, ts) VALUES (?,?,?,?,?)", (run_id, kind, key, actor, time.time()))
            return True
        except sqlite3.IntegrityError:
            return False

    def visited(self, run_id: int, kind: str, limit: int = 40) -> list[str]:
        rows = self._q("SELECT key FROM visited WHERE run_id=? AND kind=? ORDER BY ts DESC LIMIT ?", (run_id, kind, limit))
        return [r["key"] for r in rows]

    # ----------------------------------------------------------------- cache
    def cache_get(self, key: str) -> Any | None:
        rows = self._q("SELECT value, expires FROM cache WHERE key=?", (key,))
        if not rows:
            return None
        if rows[0]["expires"] < time.time():
            self._x("DELETE FROM cache WHERE key=?", (key,))
            return None
        return json.loads(rows[0]["value"])

    def cache_put(self, key: str, value: Any, ttl_hours: float) -> None:
        now = time.time()
        self._x(
            "INSERT OR REPLACE INTO cache(key, value, created, expires) VALUES (?,?,?,?)",
            (key, json.dumps(value, ensure_ascii=False, default=str), now, now + ttl_hours * 3600),
        )

    # --------------------------------------------------------------- sources
    def upsert_source(self, url: str, title: str = "") -> str:
        key = normalize_url(url)
        if not key:
            return ""
        self._x(
            "INSERT INTO sources(key, url, domain, title, grade, first_seen) VALUES (?,?,?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET title=CASE WHEN sources.title IS NULL OR sources.title='' THEN excluded.title ELSE sources.title END",
            (key, url, domain_of(url), title, reliability.source_grade(url), time.time()),
        )
        return key

    # ----------------------------------------------------------------- facts
    def add_fact(
        self,
        run_id: int,
        statement: str,
        source_url: str = "",
        quote: str = "",
        task_id: int | None = None,
        room: str = "",
        model: str = "",
        quote_verified: bool = False,
    ) -> tuple[str, int | None]:
        """Faktı əlavə edir.

        Qaytarır: ("new" | "corroborates" | "duplicate", cluster_id)
          new          - tam yeni fakt
          corroborates - oxşar fakt var idi, amma bu, YENİ mənbədir (təsdiq gücü artır)
          duplicate    - eyni fakt eyni mənbədən artıq var
        """
        statement = statement.strip()
        if len(statement) < 5:
            return "duplicate", None
        source_key = self.upsert_source(source_url) if source_url else ""
        norm_fp = fingerprint(statement)
        now = time.time()

        cluster_id = None
        for row in self._q("SELECT id, statement FROM clusters WHERE run_id=?", (run_id,)):
            if normalize(row["statement"]) == normalize(statement) or jaccard(row["statement"], statement) >= FACT_DUP_THRESHOLD:
                cluster_id = row["id"]
                break

        status = "new"
        if cluster_id is None:
            cur = self._x("INSERT INTO clusters(run_id, statement, room, created) VALUES (?,?,?,?)", (run_id, statement, room, now))
            cluster_id = int(cur.lastrowid)
        else:
            existing_sources = {r["source_key"] for r in self._q("SELECT source_key FROM facts WHERE cluster_id=?", (cluster_id,))}
            if source_key in existing_sources:
                return "duplicate", cluster_id
            status = "corroborates"

        try:
            self._x(
                "INSERT INTO facts(run_id, cluster_id, task_id, statement, norm_fp, source_url, source_key, quote, quote_verified, model, created) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, cluster_id, task_id, statement, norm_fp, source_url, source_key, quote[:1000], int(quote_verified), model, now),
            )
        except sqlite3.IntegrityError:
            return "duplicate", cluster_id
        self.rescore_cluster(cluster_id)
        return status, cluster_id

    def rescore_cluster(self, cluster_id: int) -> None:
        c = self._q("SELECT verdict FROM clusters WHERE id=?", (cluster_id,))
        if not c:
            return
        verdict = c[0]["verdict"]
        facts = self._q("SELECT source_url, quote_verified FROM facts WHERE cluster_id=?", (cluster_id,))
        domains = {domain_of(f["source_url"]) for f in facts if f["source_url"]}
        grades = [reliability.source_grade(f["source_url"]) for f in facts if f["source_url"]]
        qv = any(f["quote_verified"] for f in facts)
        grade = reliability.best_grade(grades)
        cred = reliability.credibility(len(domains), verdict, qv)
        self._x("UPDATE clusters SET grade=?, credibility=? WHERE id=?", (grade, cred, cluster_id))

    def set_verdict(self, cluster_id: int, verdict: str, note: str = "") -> None:
        self._x("UPDATE clusters SET verdict=?, verdict_note=? WHERE id=?", (verdict, note[:500], cluster_id))
        self.rescore_cluster(cluster_id)

    def clusters(self, run_id: int) -> list[dict[str, Any]]:
        out = []
        for c in self._q("SELECT * FROM clusters WHERE run_id=? ORDER BY id", (run_id,)):
            c = dict(c)
            facts = [dict(f) for f in self._q("SELECT * FROM facts WHERE cluster_id=? ORDER BY id", (c["id"],))]
            c["facts"] = facts
            c["sources"] = sorted({f["source_url"] for f in facts if f["source_url"]})
            c["domains"] = sorted({domain_of(u) for u in c["sources"]})
            c["models"] = sorted({f["model"] for f in facts if f["model"]})
            c["rating"] = f"{c['grade']}{c['credibility']}"
            out.append(c)
        return out

    def fact_count(self, run_id: int) -> int:
        return int(self._q("SELECT COUNT(*) c FROM clusters WHERE run_id=?", (run_id,))[0]["c"])

    def facts_digest(self, run_id: int, limit: int = 25, query: str = "") -> list[str]:
        """Agentlərə kontekst üçün: artıq bilinən faktların qısa siyahısı."""
        rows = self._q("SELECT statement, grade, credibility FROM clusters WHERE run_id=? ORDER BY id DESC LIMIT 400", (run_id,))
        items = [(r["statement"], f"{r['grade']}{r['credibility']}") for r in rows]
        if query:
            items.sort(key=lambda it: jaccard(it[0], query), reverse=True)
        return [f"- {s} [{rating}]" for s, rating in items[:limit]]

    def events(self, run_id: int) -> list[dict[str, Any]]:
        return [dict(r) for r in self._q("SELECT * FROM events WHERE run_id=? ORDER BY id", (run_id,))]
