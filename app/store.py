"""SQLite storage. Two UNIQUE constraints make duplicates impossible even under concurrent
retries: one on the agent's Idempotency-Key, one on the request fingerprint."""
from __future__ import annotations

import os
import sqlite3
import uuid
from datetime import datetime, timezone

from .validation import CleanRequest

SCHEMA = """
CREATE TABLE IF NOT EXISTS requests (
  id TEXT PRIMARY KEY,
  idempotency_key TEXT UNIQUE,
  fingerprint TEXT NOT NULL UNIQUE,
  service_id TEXT NOT NULL,
  name TEXT NOT NULL,
  phone TEXT,
  email TEXT,
  start_utc TEXT NOT NULL,
  notes TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'received',
  created_at TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or os.environ.get("INTAKE_DB", "intake.db")
        with self._conn() as c:
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        return c

    def get(self, request_id: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            return dict(r) if r else None

    def by_key(self, key: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM requests WHERE idempotency_key=?", (key,)).fetchone()
            return dict(r) if r else None

    def by_fingerprint(self, fp: str) -> dict | None:
        with self._conn() as c:
            r = c.execute("SELECT * FROM requests WHERE fingerprint=?", (fp,)).fetchone()
            return dict(r) if r else None

    def create(self, req: CleanRequest, key: str | None) -> tuple[dict, bool]:
        """Insert, or return the request that already exists. Returns (row, created)."""
        fp = req.fingerprint()
        row = {"id": "req_" + uuid.uuid4().hex[:12], "idempotency_key": key, "fingerprint": fp,
               "service_id": req.service_id, "name": req.name, "phone": req.phone, "email": req.email,
               "start_utc": req.start_utc.isoformat(), "notes": req.notes, "status": "received",
               "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        try:
            with self._conn() as c:
                c.execute(f"INSERT INTO requests ({','.join(row)}) VALUES ({','.join('?' * len(row))})",
                          list(row.values()))
            return row, True
        except sqlite3.IntegrityError:
            existing = (key and self.by_key(key)) or self.by_fingerprint(fp)
            if existing is None:  # should not happen: the constraint that fired must have a row behind it
                raise
            return existing, False

    def count(self) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) FROM requests").fetchone()[0]

    def recent(self, limit: int = 20) -> list[dict]:
        with self._conn() as c:
            return [dict(r) for r in c.execute("SELECT * FROM requests ORDER BY created_at DESC LIMIT ?", (limit,))]
