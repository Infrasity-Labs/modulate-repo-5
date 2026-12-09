"""SQLite call log. One row per call. Phone numbers are stored masked."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  call_sid       TEXT PRIMARY KEY,
  stream_sid     TEXT,
  caller         TEXT,
  started_at     REAL NOT NULL,
  ended_at       REAL,
  status         TEXT NOT NULL,           -- screening | completed
  decision       TEXT NOT NULL,           -- pending | allow | review | block
  reason         TEXT NOT NULL DEFAULT '',
  detail         TEXT NOT NULL DEFAULT '',
  unscreened     INTEGER NOT NULL DEFAULT 0,
  speech_ms      INTEGER NOT NULL DEFAULT 0,
  synthetic_ms   INTEGER NOT NULL DEFAULT 0,
  share          REAL NOT NULL DEFAULT 0,
  segments       TEXT NOT NULL DEFAULT '[]',
  events         TEXT NOT NULL DEFAULT '[]',
  action_status  TEXT NOT NULL DEFAULT ''
)
"""

_JSON_COLUMNS = ("segments", "events")
_COLUMNS = {
    "stream_sid", "caller", "ended_at", "status", "decision", "reason", "detail",
    "unscreened", "speech_ms", "synthetic_ms", "share", "segments", "events", "action_status",
}


def mask_number(number: str) -> str:
    """Keep the last four digits only."""
    digits = [c for c in number if c.isdigit()]
    return f"***{''.join(digits[-4:])}" if digits else ""


class CallStore:
    def __init__(self, path: str):
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            if path != ":memory:":
                # WAL with synchronous=NORMAL: a commit no longer waits for an fsync, which matters
                # because the call log is written from the event loop. A crash can lose the last
                # few updates, never corrupt the log.
                self._db.execute("PRAGMA journal_mode=WAL")
                self._db.execute("PRAGMA synchronous=NORMAL")
            self._db.execute(_SCHEMA)
            self._db.commit()

    def create(self, call_sid: str, *, stream_sid: str = "", caller: str = "") -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO calls (call_sid, stream_sid, caller, started_at, status, decision)"
                " VALUES (?, ?, ?, ?, 'screening', 'pending')",
                (call_sid, stream_sid, mask_number(caller), time.time()),
            )
            self._db.commit()

    def update(self, call_sid: str, **fields: Any) -> None:
        unknown = set(fields) - _COLUMNS
        if unknown:
            raise KeyError(f"unknown columns: {sorted(unknown)}")
        if not fields:
            return
        values = [json.dumps(v) if k in _JSON_COLUMNS else v for k, v in fields.items()]
        assignments = ", ".join(f"{k} = ?" for k in fields)
        with self._lock:
            self._db.execute(f"UPDATE calls SET {assignments} WHERE call_sid = ?", (*values, call_sid))
            self._db.commit()

    @staticmethod
    def _row(row: sqlite3.Row) -> dict[str, Any]:
        out = dict(row)
        for column in _JSON_COLUMNS:
            out[column] = json.loads(out[column])
        out["unscreened"] = bool(out["unscreened"])
        return out

    def get(self, call_sid: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM calls WHERE call_sid = ?", (call_sid,)).fetchone()
        return self._row(row) if row else None

    def recent(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT * FROM calls ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row(r) for r in rows]

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute("SELECT decision, COUNT(*) AS n FROM calls GROUP BY decision").fetchall()
        return {r["decision"]: r["n"] for r in rows}

    def close(self) -> None:
        with self._lock:
            self._db.close()
