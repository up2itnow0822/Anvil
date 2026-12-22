"""Out-of-repo SQLite WAL + FTS5 state engine for receipts, handoffs, doom-loop, solutions, and sizing."""
from __future__ import annotations

import contextlib
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from .common import (
    git_dirty_files,
    git_head_sha,
    resolve_data_dir,
    resolve_repo_root,
    scrub_secrets,
    sha256_text,
)
from .result_pages import read_result
from .solution_notes import literal_fts_query, solution_markdown
from .state_setup import initialize_state
from .tool_inputs import SQLITE_MAX_INT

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


class StateDB:
    """Thread/process-safe SQLite WAL + FTS5 store under $PLUGIN_DATA/state.sqlite."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = resolve_data_dir(str(data_dir) if data_dir else None)
        self.db_path = self.data_dir / "state.sqlite"
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + 5.0
        with self._connect() as conn:
            initialize_state(conn, SCHEMA_SQL, deadline)
        try:
            os.chmod(self.db_path, 0o600)
        except OSError:
            pass

    def record_receipt(
        self,
        repo_root: Path,
        stage: str,
        status: str,
        summary: str,
        payload: Dict[str, Any],
        head_sha: Optional[str] = None,
    ) -> Dict[str, Any]:
        head = head_sha or git_head_sha(repo_root)
        serialized = json.dumps(payload, sort_keys=True, default=str)
        digest = sha256_text(f"{repo_root}|{head}|{stage}|{status}|{serialized}")
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO receipts (repo_root, head_sha, stage, status, digest, summary, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (str(repo_root), head, stage, status, digest, summary, serialized, now),
            )
        return {
            "repo_root": str(repo_root),
            "head_sha": head,
            "stage": stage,
            "status": status,
            "digest": digest,
            "summary": summary,
            "created_at": now,
        }

    def latest_receipts(self, repo_root: Path, head_sha: Optional[str] = None) -> Dict[str, Any]:
        head = head_sha or git_head_sha(repo_root)
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT stage, status, digest, summary, head_sha, created_at
                FROM receipts
                WHERE repo_root = ? AND head_sha = ?
                ORDER BY created_at DESC
                """,
                (str(repo_root), head),
            ).fetchall()
        latest: Dict[str, Any] = {}
        for row in rows:
            stage = row["stage"]
            if stage not in latest:
                latest[stage] = dict(row)
        return {"repo_root": str(repo_root), "head_sha": head, "receipts": latest}

    def save_handoff(self, repo_root: Path, conversation_id: str, content: str) -> Dict[str, Any]:
        scrubbed = scrub_secrets(content)[:10000]
        now = time.time()
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO handoffs (repo_root, conversation_id, content, consumed, created_at) VALUES (?, ?, ?, 0, ?)",
                (str(repo_root), conversation_id or "default", scrubbed, now),
            )
        return {"saved": True, "chars": len(scrubbed), "created_at": now}

    def pop_handoff(self, repo_root: Path, consume: bool = True) -> Optional[Dict[str, Any]]:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT id, conversation_id, content, created_at
                FROM handoffs
                WHERE repo_root = ? AND consumed = 0
                ORDER BY created_at DESC LIMIT 1
                """,
                (str(repo_root),),
            ).fetchone()
            if not row:
                return None
            if consume:
                conn.execute("UPDATE handoffs SET consumed = 1 WHERE id = ?", (row["id"],))
            return dict(row)

    def record_tool_outcome(
        self,
        conversation_id: str,
        tool_name: str,
        target: str,
        error: str,
    ) -> Dict[str, Any]:
        conv = conversation_id or "default"
        now = time.time()
        with self._connect() as conn:
            if not error:
                conn.execute("DELETE FROM doom_loop WHERE conversation_id = ?", (conv,))
                return {"strikes": 0, "tripped": False}
            sig = sha256_text(f"{tool_name}|{target}|{error[:200]}")[:16]
            row = conn.execute(
                "SELECT count FROM doom_loop WHERE conversation_id = ? AND signature = ?",
                (conv, sig),
            ).fetchone()
            count = (row["count"] + 1) if row else 1
            conn.execute(
                """
                INSERT INTO doom_loop (conversation_id, signature, count, last_tool, last_error, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id, signature) DO UPDATE SET
                    count = excluded.count,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (conv, sig, count, tool_name, error[:400], now),
            )
            return {"strikes": count, "tripped": count >= 3, "signature": sig}

    def check_doom_loop(self, conversation_id: str) -> Optional[Dict[str, Any]]:
        conv = conversation_id or "default"
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT signature, count, last_tool, last_error, updated_at
                FROM doom_loop
                WHERE conversation_id = ? AND count >= 3
                ORDER BY updated_at DESC LIMIT 1
                """,
                (conv,),
            ).fetchone()
        return dict(row) if row else None

    def add_solution(
        self,
        repo_root: Path,
        title: str,
        tags: List[str],
        body: str,
        write_markdown: bool = True,
    ) -> Dict[str, Any]:
        clean_body = scrub_secrets(body)
        tag_str = ", ".join(t.strip().lower() for t in tags if t.strip())
        rel_path = ""
        # Keep file rollback active until SQLite confirms the commit.
        with contextlib.ExitStack() as files:
            with self._connect() as conn:
                if write_markdown:
                    conn.execute("BEGIN IMMEDIATE")
                    rel_path = files.enter_context(solution_markdown(conn, repo_root, title, tag_str, clean_body))
                cur = conn.execute(
                    """
                    INSERT INTO solutions (repo_root, title, tags, body, file_path, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (str(repo_root), title, tag_str, clean_body, rel_path, time.time()),
                )
                sol_id = cur.lastrowid
        return {"id": sol_id, "title": title, "tags": tag_str, "file_path": rel_path}

    def search_solutions(self, query: str, limit: int = 8) -> List[Dict[str, Any]]:
        fts_query = literal_fts_query(query)
        if not fts_query:
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT s.id, s.repo_root, s.title, s.tags, s.file_path,
                       substr(s.body, 1, 320) AS excerpt, s.created_at
                FROM solutions_fts f
                JOIN solutions s ON s.id = f.rowid
                WHERE solutions_fts MATCH ?
                ORDER BY bm25(solutions_fts)
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
        return [dict(r) for r in rows]

    def enqueue_feedback(
        self,
        repo_root: Path,
        source_stage: str,
        severity: str,
        title: str,
        evidence: str,
    ) -> Dict[str, Any]:
        now = time.time()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO feedback_queue (repo_root, source_stage, severity, title, evidence, status, created_at)
                VALUES (?, ?, ?, ?, ?, 'open', ?)
                """,
                (str(repo_root), source_stage, severity, title, scrub_secrets(evidence)[:2000], now),
            )
            item_id = cur.lastrowid
        return {"id": item_id, "source_stage": source_stage, "severity": severity, "title": title, "status": "open"}

    def list_feedback(self, repo_root: Path, status: str = "open", limit: int = 25,
                      before_id: Optional[int] = None) -> List[Dict[str, Any]]:
        query = """SELECT id, source_stage, severity, title, evidence, status, created_at
                   FROM feedback_queue WHERE repo_root = ? AND status = ?"""
        params: List[Any] = [str(repo_root), status]
        if before_id is not None:
            query += " AND id < ?"
            params.append(before_id)
        query += " ORDER BY id DESC LIMIT ?"
        with self._connect() as conn:
            return [dict(row) for row in conn.execute(query, [*params, limit])]

    def feedback_page(self, repo_root: Path, status: str = "open", limit: int = 25,
                      before_id: Optional[int] = None) -> Dict[str, Any]:
        rows = self.list_feedback(repo_root, status, min(limit + 1, SQLITE_MAX_INT), before_id)
        items = rows[:limit]
        return {"items": items, "next_before_id": items[-1]["id"] if len(rows) > limit else None}

    def open_feedback_summary(self, repo_root: Path) -> Dict[str, Any]:
        with self._connect() as conn:
            conn.execute("BEGIN")
            total = conn.execute(
                "SELECT count(*) FROM feedback_queue WHERE repo_root = ? AND status = 'open'", (str(repo_root),)
            ).fetchone()[0]
            rows = conn.execute(
                """SELECT id, source_stage, severity, title, evidence, status, created_at
                   FROM feedback_queue WHERE repo_root = ? AND status = 'open' ORDER BY id DESC LIMIT 5""",
                (str(repo_root),),
            ).fetchall()
        return {"open_feedback_count": total, "open_feedback": [dict(row) for row in rows]}


def _ceremony_spec(track: str) -> tuple[str, List[str], List[str]]:
    specs = {
        "Full": (
            "Broad product/release scope or large surface area (>=8 files or >=300 LOC)",
            ["research", "plan", "build", "review", "uat", "ship", "market", "maintain"],
            ["GOAL.md", "SPEC.md", "uat/UAT-LOG.md", ".agents/product-marketing.md", "docs/solutions/"],
        ),
        "Standard": (
            "Multi-file feature/refactor scope (>2 files or >50 LOC)",
            ["plan", "build", "review", "uat", "ship"],
            ["GOAL.md or concise plan", "HEAD-pinned quality+security receipt"],
        ),
        "Tiny": (
            "Small bounded change (<=2 files and <=50 LOC); skip ceremony overhead",
            ["build", "verify"],
            ["None (guardrails + fresh verification only)"],
        ),
    }
    return specs[track]


def _pick_track(desc: str, n_files: int, loc: int) -> str:
    full_kw = ("new product", "from scratch", "greenfield", "major release", "launch", "go-to-market", "gtm", "full lifecycle", "v1.0", "migration", "security architecture", "plugin")
    if n_files >= 8 or loc >= 300 or any(k in desc for k in full_kw):
        return "Full"
    std_kw = ("feature", "refactor", "endpoint", "api", "schema", "auth", "database", "workflow", "integration", "upgrade")
    if n_files >= 3 or loc > 50 or any(k in desc for k in std_kw):
        return "Standard"
    return "Tiny"


def classify_ceremony(
    task_description: str = "",
    touched_files: Optional[List[str]] = None,
    estimated_loc: Optional[int] = None,
    repo_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """Invariant I-3: Adaptive 3-Track Sizing (Tiny / Standard / Full)."""
    files = touched_files if touched_files is not None else (git_dirty_files(repo_root) if repo_root else [])
    loc = estimated_loc or 0
    track = _pick_track((task_description or "").lower(), len(files), loc)
    reason, stages, arts = _ceremony_spec(track)
    return {"track": track, "reasons": [reason], "required_stages": stages, "recommended_artifacts": arts, "touched_file_count": len(files), "estimated_loc": loc}


ENGINE_STAGES = frozenset({"quality", "security", "uat", "ship", "market"})


def run_state_tool(
    action: str,
    cwd: Optional[str] = None,
    data_dir: Optional[Path] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    act = (action or "status").strip().lower()
    if act == "result_read":
        return read_result(data_dir or resolve_data_dir(), kwargs.get("result_id"), kwargs.get("offset", 0))
    stage = str(kwargs.get("stage", "custom")).strip()
    if act == "record_receipt" and (not stage or stage.lower() in ENGINE_STAGES):
        return {"status": "error", "error": "Use a nonempty manual receipt stage. Engine receipts require the actual check."}
    repo = resolve_repo_root(cwd)
    db = StateDB(data_dir)

    def _status() -> Dict[str, Any]:
        receipts = db.latest_receipts(repo)
        return {
            "status": "ok",
            "repo_root": str(repo),
            "head_sha": receipts["head_sha"],
            "receipts": receipts["receipts"],
            **db.open_feedback_summary(repo),
            "pending_handoff": bool(db.pop_handoff(repo, consume=False)),
            "db_path": str(db.db_path),
        }

    dispatch = {
        "classify": lambda: classify_ceremony(str(kwargs.get("task", "")), kwargs.get("files"), kwargs.get("estimated_loc"), repo),
        "status": _status,
        "record_receipt": lambda: db.record_receipt(repo, stage, str(kwargs.get("status", "pass")), str(kwargs.get("summary", "")), kwargs.get("payload", {})),
        "handoff_save": lambda: db.save_handoff(repo, str(kwargs.get("conversation_id", "default")), str(kwargs.get("content", ""))),
        "handoff_load": lambda: (lambda item: {"found": bool(item), "handoff": item})(db.pop_handoff(repo, consume=bool(kwargs.get("consume", True)))),
        "solution_add": lambda: db.add_solution(repo, str(kwargs.get("title", "Untitled Solution")), [str(t) for t in (kwargs.get("tags") or [])], str(kwargs.get("body", "")), bool(kwargs.get("write_markdown", True))),
        "solution_search": lambda: {"query": str(kwargs.get("query", "")), "matches": db.search_solutions(str(kwargs.get("query", "")), int(kwargs.get("limit", 8)))},
        "feedback_add": lambda: db.enqueue_feedback(repo, str(kwargs.get("source_stage", "maintain")), str(kwargs.get("severity", "medium")), str(kwargs.get("title", "")), str(kwargs.get("evidence", ""))),
        "feedback_list": lambda: db.feedback_page(repo, str(kwargs.get("status", "open")), kwargs.get("limit", 25), kwargs.get("before_id")),
    }
    fn = dispatch.get(act)
    return fn() if fn else {"status": "error", "error": f"Unknown state action: {action}"}
