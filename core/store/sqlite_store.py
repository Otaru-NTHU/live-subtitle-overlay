"""Append-only SQLite session log (SPEC §7).

Rows are only ever INSERTed: each segment change is a new ``segment_revisions``
row. Writes go through a background thread so the event loop never blocks on disk.
"""

from __future__ import annotations

import json
import queue
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from core.models import Segment

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    started_at REAL NOT NULL,
    source_lang TEXT NOT NULL,
    meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS segment_revisions (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    seg_id INTEGER NOT NULL,
    rev INTEGER NOT NULL,
    status TEXT NOT NULL,
    src_text TEXT NOT NULL,
    tr_json TEXT NOT NULL,
    t_start REAL NOT NULL,
    t_end REAL NOT NULL,
    engine TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_segrev_session ON segment_revisions(session_id, seg_id, rev);
CREATE TABLE IF NOT EXISTS engine_events (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    engine TEXT NOT NULL,
    detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS latency_samples (
    row_id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    seg_id INTEGER NOT NULL,
    ts REAL NOT NULL,
    latency_ms REAL NOT NULL
);
"""

_STOP = object()


class SessionStore:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._queue: queue.Queue[Any] = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="session-store", daemon=True)
        self._ready = threading.Event()
        self._thread.start()
        self._ready.wait()

    # -------------------------------------------------------------- write --

    def start_session(self, session_id: str, source_lang: str, meta: dict[str, Any]) -> None:
        self._put(
            "INSERT INTO sessions(id, started_at, source_lang, meta_json) VALUES (?,?,?,?)",
            (session_id, time.time(), source_lang, json.dumps(meta, ensure_ascii=False)),
        )

    def add_revision(self, session_id: str, seg: Segment) -> None:
        self._put(
            "INSERT INTO segment_revisions(session_id, seg_id, rev, status, src_text, tr_json,"
            " t_start, t_end, engine, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (
                session_id,
                seg.id,
                seg.rev,
                seg.status,
                seg.src_text,
                json.dumps(seg.tr, ensure_ascii=False),
                seg.t_start,
                seg.t_end,
                seg.engine,
                time.time(),
            ),
        )

    def add_engine_event(self, session_id: str, kind: str, engine: str, detail: str) -> None:
        self._put(
            "INSERT INTO engine_events(session_id, ts, kind, engine, detail) VALUES (?,?,?,?,?)",
            (session_id, time.time(), kind, engine, detail),
        )

    def add_latency(self, session_id: str, seg_id: int, latency_ms: float) -> None:
        self._put(
            "INSERT INTO latency_samples(session_id, seg_id, ts, latency_ms) VALUES (?,?,?,?)",
            (session_id, seg_id, time.time(), latency_ms),
        )

    def flush(self) -> None:
        done = threading.Event()
        self._queue.put(done)
        done.wait()

    def close(self) -> None:
        self._queue.put(_STOP)
        self._thread.join(timeout=5)

    # --------------------------------------------------------------- read --

    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        self.flush()
        con = sqlite3.connect(self.path)
        con.row_factory = sqlite3.Row
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    # ------------------------------------------------------------- thread --

    def _put(self, sql: str, params: tuple) -> None:
        self._queue.put((sql, params))

    def _run(self) -> None:
        con = sqlite3.connect(self.path)
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SCHEMA)
        con.commit()
        self._ready.set()
        while True:
            item = self._queue.get()
            batch = [item]
            while not self._queue.empty() and len(batch) < 200:
                batch.append(self._queue.get_nowait())
            stop = False
            waiters = []
            for entry in batch:
                if entry is _STOP:
                    stop = True
                elif isinstance(entry, threading.Event):
                    waiters.append(entry)
                else:
                    con.execute(*entry)
            con.commit()
            for w in waiters:
                w.set()
            if stop:
                con.close()
                return
