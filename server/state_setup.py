"""Bounded, idempotent SQLite state initialization."""
from __future__ import annotations

import sqlite3
import sys
import time


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS receipts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_root TEXT NOT NULL,
    head_sha TEXT NOT NULL,
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    digest TEXT NOT NULL,
    summary TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_receipts_lookup
    ON receipts (repo_root, head_sha, stage, created_at DESC);

CREATE TABLE IF NOT EXISTS handoffs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_root TEXT NOT NULL,
    conversation_id TEXT NOT NULL,
    content TEXT NOT NULL,
    consumed INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_handoffs_repo
    ON handoffs (repo_root, consumed, created_at DESC);

CREATE TABLE IF NOT EXISTS doom_loop (
    conversation_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    count INTEGER NOT NULL,
    last_tool TEXT NOT NULL,
    last_error TEXT NOT NULL,
    updated_at REAL NOT NULL,
    PRIMARY KEY (conversation_id, signature)
);

CREATE TABLE IF NOT EXISTS solutions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_root TEXT NOT NULL,
    title TEXT NOT NULL,
    tags TEXT NOT NULL,
    body TEXT NOT NULL,
    file_path TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS solutions_fts USING fts5(
    title, tags, body, content='solutions', content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS solutions_ai AFTER INSERT ON solutions BEGIN
    INSERT INTO solutions_fts(rowid, title, tags, body)
    VALUES (new.id, new.title, new.tags, new.body);
END;

CREATE TRIGGER IF NOT EXISTS solutions_ad AFTER DELETE ON solutions BEGIN
    INSERT INTO solutions_fts(solutions_fts, rowid, title, tags, body)
    VALUES ('delete', old.id, old.title, old.tags, old.body);
END;

CREATE TABLE IF NOT EXISTS feedback_queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    repo_root TEXT NOT NULL,
    source_stage TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    evidence TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_feedback_repo
    ON feedback_queue (repo_root, status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_feedback_page ON feedback_queue (repo_root, status, id);
"""


def _is_contention(exc: sqlite3.OperationalError) -> bool:
    if sys.version_info >= (3, 11):
        code = getattr(exc, "sqlite_errorcode", None)
        if code is not None:
            return code & 0xff in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    # Older Python releases do not expose sqlite_errorcode.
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
