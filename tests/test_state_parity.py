"""CLI and MCP state operations against one disposable Git repository and database."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]


class TestStateParity(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        workspace = Path(temporary.name).resolve()
        self.repo = workspace / "project"
        self.repo.mkdir()
        self.data = workspace / "sqlite data"
        home = workspace / "home"
        home.mkdir()
        self.env = {
            "HOME": str(home), "PATH": os.environ.get("PATH", os.defpath), "PYTHONPATH": str(ROOT),
            "ANVIL_SKIP_LIVE_GH": "1", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
        }
        self.git("init", "-q")
        self.git("-c", "user.name=State Fixture", "-c", "user.email=state@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", "Fixture")
        self.head = self.git("rev-parse", "HEAD")

    def run_process(self, *args: str, input_text: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            args, cwd=self.repo, env=self.env, input=input_text, capture_output=True, text=True, timeout=15,
        )

    def git(self, *args: str) -> str:
        result = self.run_process("git", *args)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def cli(self, *args: str, error: str = "") -> dict[str, Any]:
        result = self.run_process(
            sys.executable, "-B", "-m", "server.cli", "--data-dir", str(self.data),
            "--cwd", str(self.repo), "state", *args,
        )
        if error:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(error, (result.stdout + result.stderr).lower())
            return {}
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def mcp(self, action: str, *, error: bool = False, **arguments: Any) -> dict[str, Any]:
        messages = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "state-parity-test", "version": "1"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {
                "name": "anvil_state", "arguments": dict(arguments, action=action, cwd=str(self.repo)),
            }},
        ]
        requests = "".join(json.dumps(dict(message, jsonrpc="2.0")) + "\n" for message in messages)
        result = self.run_process(
            sys.executable, "-B", "-m", "server.mcp_server", "--data-dir", str(self.data), input_text=requests,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        initialized, reply = map(json.loads, result.stdout.splitlines())
        self.assertEqual(initialized["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(reply["id"], 2)
        envelope = reply["result"]
        self.assertIs(envelope["isError"], error, envelope)
        return envelope["structuredContent"]

    def receipt_rows(self) -> list[tuple[str, str, str, str]]:
        with closing(sqlite3.connect(str(self.data / "state.sqlite"))) as conn:
            return conn.execute("SELECT stage, status, summary, payload_json FROM receipts ORDER BY id").fetchall()

    def test_classify_accepts_explicit_estimates_and_files(self) -> None:
        files = ["one.py", "two with spaces.py"]
        task = "Rename a label"
        result = self.cli("classify", "--task", task, "--estimated-loc", "300", "--files", *files)
        self.assertEqual((result["track"], result["estimated_loc"], result["touched_file_count"]), ("Full", 300, 2))
        self.assertEqual(result, self.mcp("classify", task=task, estimated_loc=300, files=files))

    def test_classify_distinguishes_omitted_and_empty_files(self) -> None:
        for index in range(3):
            (self.repo / f"dirty-{index}.txt").touch()
        inferred = self.cli("classify")
        self.assertEqual((inferred["track"], inferred["touched_file_count"]), ("Standard", 3))
        self.assertEqual(self.mcp("classify"), inferred)
        explicit = self.cli("classify", "--files")
        self.assertEqual((explicit["track"], explicit["touched_file_count"]), ("Tiny", 0))
        self.assertEqual(self.mcp("classify", files=[]), explicit)

    def test_receipt_round_trips_and_rejects_invalid_payload_without_writing(self) -> None:
        summary = "Reviewed delivery plan"
        payload = {"steps": ["document", "review"], "approved": False, "scope": {"files": 2}}
        receipt = self.cli(
            "record_receipt", "--stage", "plan", "--status", "pass", "--summary", summary,
            "--payload", json.dumps(payload),
        )
        found = self.mcp("status")["receipts"]["plan"]
        self.assertEqual((found["digest"], found["head_sha"]), (receipt["digest"], self.head))
        self.assertEqual((found["status"], found["summary"]), ("pass", summary))
        rows = self.receipt_rows()
        self.assertEqual(len(rows), 1)
        stage, status, stored_summary, serialized = rows[0]
        self.assertEqual((stage, status, stored_summary, json.loads(serialized)), ("plan", "pass", summary, payload))

        self.cli("record_receipt", "--stage", "plan", "--payload", "[]", error="payload")
        self.assertEqual(self.receipt_rows(), rows)
        result = self.mcp("record_receipt", stage="plan", payload=[], error=True)
        self.assertIn("payload", result["error"].lower())
        self.assertEqual(self.receipt_rows(), rows)

    def test_manual_receipts_cannot_certify_engine_stages(self) -> None:
        args = {"stage": "custom", "status": "pass", "summary": "Reviewed notes", "payload": {}}
        cli_receipt = self.cli("record_receipt", "--stage", "custom", "--status", "pass")
        mcp_receipt = self.mcp("record_receipt", **args)
        self.assertEqual((cli_receipt["stage"], mcp_receipt["stage"]), ("custom", "custom"))
        self.assertEqual(mcp_receipt["status"], "pass")
        before = self.receipt_rows()
        self.assertEqual(len(before), 2)
        for stage in ("quality", "security", "uat", "ship", "market"):
            with self.subTest(stage=stage):
                self.cli("record_receipt", "--stage", stage, "--status", "pass", error="stage")
                rejected = self.mcp("record_receipt", error=True, **dict(args, stage=stage))
                self.assertIn("stage", rejected["error"].lower())
                self.assertEqual(self.receipt_rows(), before)

    def test_handoff_peeks_then_consumes_across_interfaces(self) -> None:
        note = "Continue reviewing the layout."
        self.cli("handoff_save", "--conversation-id", "previous-chat", "--content", note)
        first = self.cli("handoff_load", "--no-consume")
        self.assertTrue(first["found"])
        self.assertEqual((first["handoff"]["conversation_id"], first["handoff"]["content"]), ("previous-chat", note))
        invalid = self.mcp("handoff_load", consume="false", error=True)
        self.assertIn("consume", invalid["error"].lower())
        self.assertEqual(self.mcp("handoff_load", consume=False), first)
        self.assertEqual(self.cli("handoff_load", "--consume"), first)
        self.assertFalse(self.mcp("handoff_load")["found"])

    def test_solution_tags_limit_and_markdown_control(self) -> None:
        invalid = self.mcp("solution_add", title="Invalid note", body="Reject this.", write_markdown="false", error=True)
        self.assertIn("write_markdown", invalid["error"].lower())
        self.assertEqual(self.mcp("solution_search", query="Invalid")["matches"], [])
        self.assertFalse((self.repo / "docs" / "solutions").exists())
        first = self.cli(
            "solution_add", "--title", "Layout notes", "--tags", "layout", "review",
            "--body", "Document the spacing.", "--no-write-markdown",
        )
        second = self.mcp("solution_add", title="Layout checklist", tags=["layout"], body="Check spacing.", write_markdown=False)
        for entry in (first, second):
            self.assertEqual(entry["file_path"], "")
        self.assertFalse((self.repo / "docs" / "solutions").exists())

        matches = self.mcp("solution_search", query="layout", limit=2)["matches"]
        self.assertEqual({row["title"]: row["tags"] for row in matches}, {
            "Layout notes": "layout, review", "Layout checklist": "layout",
        })
        limited = self.cli("solution_search", "--query", "layout", "--limit", "1")
        self.assertEqual(len(limited["matches"]), 1)
        self.assertEqual(limited, self.mcp("solution_search", query="layout", limit=1))

    def test_repeated_solution_notes_keep_distinct_files_and_bodies(self) -> None:
        """REQ-014: preserve existing notes and files under overlapping writers."""
        title = "Same title"
        first = self.cli("solution_add", "--title", title, "--body", "Original body")
        original = self.repo / first["file_path"]
        original_bytes = original.read_bytes()
        occupied = original.with_name(original.stem + "-2.md")
        occupied.write_bytes(b"User-owned note\n")
        with ThreadPoolExecutor(max_workers=2) as pool:
            cli = pool.submit(self.cli, "solution_add", "--title", title, "--body", "CLI body")
            mcp = pool.submit(self.mcp, "solution_add", title=title, body="MCP body")
            new = [cli.result(), mcp.result()]
        paths = [self.repo / note["file_path"] for note in new]
        self.assertEqual(len({original, occupied, *paths}), 4)
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertEqual(occupied.read_bytes(), b"User-owned note\n")
        for path, body in zip(paths, ("CLI body", "MCP body")):
            self.assertIn(body, path.read_text(encoding="utf-8"))
        found = self.mcp("solution_search", query=title)["matches"]
        self.assertEqual({(r["id"], r["file_path"]) for r in found},
                         {(r["id"], r["file_path"]) for r in [first, *new]})

    def test_failed_solution_insert_rolls_back_only_the_new_file(self) -> None:
        """REQ-014: a real SQLite write rejection leaves the original note intact."""
        first = self.cli("solution_add", "--title", "Rollback", "--body", "Kept")
        path = self.repo / first["file_path"]
        original = path.read_bytes()
        with closing(sqlite3.connect(str(self.data / "state.sqlite"))) as conn:
            conn.execute("""CREATE TRIGGER reject_note BEFORE INSERT ON solutions
                            BEGIN SELECT RAISE(ABORT, 'fixture rejection'); END""")
        self.cli("solution_add", "--title", "Rollback", "--body", "Rejected", error="fixture rejection")
        self.assertEqual(list(path.parent.iterdir()), [path])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.mcp("solution_search", query="Rejected")["matches"], [])

    def test_solution_search_uses_indexed_token_boundaries(self) -> None:
        """REQ-014: each of the first eight whitespace terms is a literal FTS phrase."""
        note = self.cli("solution_add", "--title", "Identifiers", "--body", 'Cargo.toml React.useEffect A"B')
        self.mcp("solution_add", title="Other", body="toml React A separate B")
        for term in ("Cargo.toml", "React.useEffect", 'A"B', "noMatch Cargo.toml"):
            with self.subTest(term=term):
                rows = self.mcp("solution_search", query=term)["matches"]
                self.assertEqual([r["id"] for r in rows], [note["id"]])
        self.assertEqual(self.cli("solution_search", "--query", ".....")["matches"], [])
        seventh = "absent " * 7
        eighth = self.cli("solution_search", "--query", seventh + "Cargo.toml")["matches"]
        self.assertEqual([row["id"] for row in eighth], [note["id"]])
        ninth = self.cli("solution_search", "--query", seventh + "absent Cargo.toml")["matches"]
        self.assertEqual(ninth, [])

    def seed_feedback(self, evidence: str = "") -> list[int]:
        self.cli("feedback_add", "--title", "Oldest", "--evidence", evidence)
        schema = """INSERT INTO feedback_queue(repo_root, source_stage, severity, title, evidence, status, created_at)
                    VALUES (?, 'maintain', 'low', 'Item', ?, ?, ?)"""
        with closing(sqlite3.connect(str(self.data / "state.sqlite"))) as conn, conn:
            for n in range(25):
                conn.execute(schema, (str(self.repo), evidence, "open", 100 - n))
            conn.execute(schema, (str(self.repo), evidence, "closed", 200))
            conn.execute(schema, (str(self.repo.parent), evidence, "open", 300))
            return [r[0] for r in conn.execute(
                "SELECT id FROM feedback_queue WHERE repo_root = ? AND status = 'open' ORDER BY id DESC",
                (str(self.repo),),
            )]

    def test_feedback_count_filters_and_stable_cursor(self) -> None:
        """REQ-015: count the entire open queue and page by descending filtered IDs."""
        ids = self.seed_feedback()
        status = self.mcp("status")
        self.assertEqual(status["open_feedback_count"], 26)
        self.assertEqual([row["id"] for row in status["open_feedback"]], ids[:5])
        result = self.cli("feedback_list")
        full = json.loads(Path(result["_spilled_full_output"]).read_text()) if "_spilled_full_output" in result else result
        self.assertEqual([row["id"] for row in full["items"]], ids[:25])
        self.assertEqual(full["next_before_id"], ids[24])
        all_rows = self.mcp("feedback_list", limit=2**63-1)
        if "_spilled_full_output" in all_rows:
            all_rows = json.loads(Path(all_rows["_spilled_full_output"]).read_text())
        self.assertEqual([row["id"] for row in all_rows["items"]], ids)
        self.assertIsNone(all_rows["next_before_id"])
        self.cli("feedback_add", "--title", "New arrival")
        rest = self.mcp("feedback_list", before_id=full["next_before_id"])
        self.assertEqual([row["id"] for row in rest["items"]], ids[25:])
        self.assertIsNone(rest["next_before_id"])
        page = self.cli("feedback_list", "--limit", "2", "--before-id", str(ids[0]))
        self.assertEqual([row["id"] for row in page["items"]], ids[1:3])
        self.assertEqual(page["next_before_id"], ids[2])
        closed = self.mcp("feedback_list", status="closed", limit=1)
        self.assertEqual([r["status"] for r in closed["items"]], ["closed"])
        self.assertIsNone(closed["next_before_id"])
        self.assertEqual(self.cli("feedback_list", "--before-id", "1"), {"items": [], "next_before_id": None})
        self.assertIn("before_id", self.mcp("feedback_list", before_id=0, error=True)["error"])
        self.cli("feedback_list", "--before-id", "-1", error="before_id")

    def test_feedback_cursor_visits_every_visible_id_across_spills(self) -> None:
        """REQ-015: response compaction keeps the count and a usable page cursor."""
        ids = self.seed_feedback("e" * 1900)
        status = self.cli("status")
        self.assertEqual(status["open_feedback_count"], len(ids))
        self.assertEqual([r["id"] for r in status["open_feedback"]], ids[:5])
        result = self.mcp("feedback_list", limit=len(ids))
        self.assertIn("_spilled_full_output", result)
        seen = []
        for _ in ids:
            visible_ids = [r["id"] for r in result["items"]]
            self.assertTrue(visible_ids)
            seen.extend(visible_ids)
            cursor = result["next_before_id"]
            if cursor is None:
                break
            self.assertEqual(cursor, visible_ids[-1])
            result = self.cli("feedback_list", "--limit", str(len(ids)), "--before-id", str(cursor))
        self.assertEqual(seen, ids)
