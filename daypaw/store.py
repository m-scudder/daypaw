"""SQLite storage. One row per session; each tick is one committed transaction,
so a crash loses at most the last few seconds."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Union

from .models import Session
from .timeutil import from_iso, to_iso

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id        INTEGER PRIMARY KEY,
    start_utc TEXT NOT NULL,
    end_utc   TEXT NOT NULL,
    app       TEXT NOT NULL DEFAULT '',
    title     TEXT NOT NULL DEFAULT '',
    state     TEXT NOT NULL CHECK (state IN ('active', 'idle')),
    url       TEXT NOT NULL DEFAULT '',
    CHECK (end_utc >= start_utc)
);
CREATE INDEX IF NOT EXISTS idx_sessions_start ON sessions (start_utc);
CREATE INDEX IF NOT EXISTS idx_sessions_end ON sessions (end_utc);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""
SCHEMA_VERSION = "2"


class Store:
    def __init__(self, path: Union[str, Path]):
        self.path = str(path)
        # isolation_level=None: we control transactions explicitly.
        self.conn = sqlite3.connect(self.path, isolation_level=None, timeout=10)
        if self.path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.executescript(SCHEMA)
        columns = {r[1] for r in self.conn.execute("PRAGMA table_info(sessions)")}
        if "url" not in columns:  # databases from version 1
            self.conn.execute("ALTER TABLE sessions ADD COLUMN url TEXT NOT NULL DEFAULT ''")
        self.conn.execute(
            "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema_version', ?)", (SCHEMA_VERSION,))
        self._depth = 0

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self._depth:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        self.conn.execute("BEGIN IMMEDIATE")
        self._depth = 1
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        else:
            self.conn.execute("COMMIT")
        finally:
            self._depth = 0

    def open_session(self, start: int, end: int, app: str, title: str, state: str,
                     url: str = "") -> int:
        cur = self.conn.execute(
            "INSERT INTO sessions (start_utc, end_utc, app, title, state, url) VALUES (?, ?, ?, ?, ?, ?)",
            (to_iso(start), to_iso(end), app, title, state, url or ""),
        )
        return int(cur.lastrowid)

    def set_end(self, session_id: int, end: int) -> None:
        self.conn.execute("UPDATE sessions SET end_utc = ? WHERE id = ?", (to_iso(end), session_id))

    def delete(self, session_id: int) -> None:
        self.conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    def sessions_between(self, start: int, end: int) -> list[Session]:
        """Sessions overlapping [start, end), ordered by start."""
        rows = self.conn.execute(
            "SELECT id, start_utc, end_utc, app, title, state, url FROM sessions "
            "WHERE start_utc < ? AND end_utc > ? ORDER BY start_utc, id",
            (to_iso(end), to_iso(start)),
        ).fetchall()
        return [Session(r[0], from_iso(r[1]), from_iso(r[2]), r[3], r[4], r[5], r[6]) for r in rows]

    def active_seconds(self, start: int, end: int) -> int:
        """Active time of the sessions that started in [start, end). Sessions never cross midnight."""
        return int(self.conn.execute(
            "SELECT COALESCE(SUM(strftime('%s', end_utc) - strftime('%s', start_utc)), 0) FROM sessions "
            "WHERE state = 'active' AND start_utc >= ? AND start_utc < ?", (to_iso(start), to_iso(end))).fetchone()[0])

    def all_sessions(self) -> list[Session]:
        rows = self.conn.execute(
            "SELECT id, start_utc, end_utc, app, title, state, url FROM sessions ORDER BY start_utc, id"
        ).fetchall()
        return [Session(r[0], from_iso(r[1]), from_iso(r[2]), r[3], r[4], r[5], r[6]) for r in rows]

    def count(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0])

    def close(self) -> None:
        self.conn.close()

    def __del__(self):
        try:
            self.conn.close()
        except Exception:
            pass
