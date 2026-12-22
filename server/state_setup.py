"""Bounded, idempotent SQLite state initialization."""
from __future__ import annotations

import sqlite3
import time


def _is_contention(exc: sqlite3.OperationalError) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    if code is not None:
        return code & 0xff in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    # Python 3.9 does not expose sqlite_errorcode.
    return str(exc) in ("database is locked", "database table is locked", "database schema is locked")


def initialize_state(conn: sqlite3.Connection, schema: str, deadline: float) -> None:
    """Retry only the idempotent setup statements until the shared deadline."""
    # A SQLite busy timeout renews on each statement in executescript.
    # Keep all lock waits here instead, on this setup-only connection.
    conn.execute("PRAGMA busy_timeout=0")
    while True:
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.executescript(schema)
            return
        except sqlite3.OperationalError as exc:
            remaining = deadline - time.monotonic()
            if not _is_contention(exc) or remaining <= 0:
                raise
            time.sleep(min(0.05, remaining))
            if time.monotonic() >= deadline:
                raise
