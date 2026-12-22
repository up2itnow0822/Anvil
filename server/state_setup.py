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
    while True:
        remaining = max(0.0, deadline - time.monotonic())
        # Limit each SQLite wait so retries also cover immediate BUSY returns.
        conn.execute(f"PRAGMA busy_timeout={min(100, int(remaining * 1000))}")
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
