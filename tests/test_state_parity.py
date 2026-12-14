"""CLI and MCP state operations against one disposable Git repository and database."""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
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
