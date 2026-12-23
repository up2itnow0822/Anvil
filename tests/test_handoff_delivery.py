"""REQ-022: deliver complete handoffs at most once across public entry points."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from server.state_db import StateDB, run_state_tool


ROOT = Path(__file__).resolve().parents[1]
CLAIM_WORKER = """
import sys, time
from pathlib import Path
from server.cli import main

repo, data, gate = map(Path, sys.argv[1:4])
worker = sys.argv[4]
(gate / ('ready-' + worker)).touch()
while not (gate / 'go').exists():
    time.sleep(0.01)
(gate / ('started-' + worker)).touch()
raise SystemExit(main(['--data-dir', str(data), '--cwd', str(repo), 'state', 'handoff_load']))
"""


class TestHandoffDelivery(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "project"
        self.repo.mkdir()
        self.data = self.root / "data"
        home = self.root / "home"
        home.mkdir()
        self.env = dict(os.environ, HOME=str(home), USERPROFILE=str(home), PYTHONPATH=str(ROOT), PYTHONUTF8="1",
                        ANVIL_DATA_DIR=str(self.data), GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        self.process("git", "init", "-q").check_returncode()
        (self.repo / ".anvil.json").write_text('{"hostContext": false}', encoding="utf-8")

    def process(self, *args: str, input_text: str = "") -> subprocess.CompletedProcess:
        return subprocess.run(args, cwd=self.repo, env=self.env, input=input_text,
                              capture_output=True, encoding="utf-8", timeout=12)

    def cli(self, *args: str, error: bool = False) -> dict:
        proc = self.process(sys.executable, "-B", "-m", "server.cli", "--data-dir", str(self.data),
                            "--cwd", str(self.repo), "state", *args)
        self.assertEqual(proc.returncode, int(error), proc.stderr or proc.stdout[:500])
        return json.loads(proc.stdout)

    def mcp(self, action: str, *, error: bool = False, **arguments) -> dict:
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "anvil_state", "arguments": dict(arguments, action=action, cwd=str(self.repo)),
        }}
        proc = self.process(sys.executable, "-B", "-m", "server.mcp_server", "--data-dir", str(self.data),
                            input_text=json.dumps(request) + "\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        envelope = json.loads(proc.stdout)["result"]
        self.assertIs(envelope["isError"], error, envelope)
        return envelope["structuredContent"]

    def hook(self, host: str) -> dict:
        payload = {"cwd": str(self.repo)}
        if host == "claude":
            payload.update(hook_event_name="SessionStart", session_id="new-session", source="startup")
        else:
            payload.update(hookEventName="SessionStart", conversationId="new-session")
        proc = self.process(sys.executable, "-B", "-m", "server.hook_engine", "session-start", "--platform", host,
                            input_text=json.dumps(payload))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return json.loads(proc.stdout)

    def recover(self, result_id: str) -> dict:
        self.assertRegex(result_id, r"\A[0-9a-f]{32}\Z")
        chunks, offset = [], 0
        while True:
            page = self.mcp("result_read", result_id=result_id, offset=offset)
            self.assertEqual((page["status"], page["offset"]), ("ok", offset))
            self.assertLessEqual(len(json.dumps(page, indent=2)), 5800)
            chunks.append(page["chunk"])
            end = offset + len(page["chunk"])
            self.assertLessEqual(end, page["total_bytes"])
            if page["next_offset"] is None:
                self.assertEqual(end, page["total_bytes"])
                return json.loads("".join(chunks))
            self.assertGreater(end, offset)
            self.assertEqual(page["next_offset"], end)
            offset = end

    def assert_handoff(self, report: dict, content: str) -> None:
        self.assertIs(report["found"], True)
        self.assertEqual(report["handoff"]["content"], content)

    def wait_for_workers(self, marker: str, workers: list[subprocess.Popen]) -> None:
        deadline = time.monotonic() + 8
        while len(list(self.root.glob(marker + "-*"))) != len(workers):
            if time.monotonic() >= deadline or any(worker.poll() is not None for worker in workers):
                self.fail(f"Claim workers did not reach {marker}")
            time.sleep(0.01)

    def test_six_readers_cannot_claim_the_same_handoff(self) -> None:
        note = "Continue with the pending draft."
        self.cli("handoff_save", "--content", note)
        workers = []
        try:
            for index in range(6):
                workers.append(subprocess.Popen(
                    [sys.executable, "-B", "-c", CLAIM_WORKER, str(self.repo), str(self.data), str(self.root), str(index)],
                    cwd=self.repo, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8",
                ))
            self.wait_for_workers("ready", workers)
            with closing(sqlite3.connect(str(self.data / "state.sqlite"))) as writer:
                writer.execute("BEGIN IMMEDIATE")
                (self.root / "go").touch()
                self.wait_for_workers("started", workers)
                self.assert_handoff(self.cli("handoff_load", "--no-consume"), note)
                # Give every prestarted process time to enter its SQLite call under the lock.
                time.sleep(0.15)
                self.assertTrue(all(worker.poll() is None for worker in workers))
                writer.rollback()
            returned = []
            for worker in workers:
                out, err = worker.communicate(timeout=10)
                self.assertEqual(worker.returncode, 0, err)
                returned.append(json.loads(out))
        finally:
            for worker in workers:
                if worker.poll() is None:
                    worker.kill()
                worker.communicate()

        claimed = [report for report in returned if report["found"]]
        self.assertEqual(len(claimed), 1)
        self.assert_handoff(claimed[0], note)
        self.assertEqual(self.cli("handoff_load"), {"found": False, "handoff": None})

    def test_missing_or_blank_save_preserves_previous_short_handoff(self) -> None:
        note = "Retain the original decision."
        self.assertTrue(self.cli("handoff_save", "--content", note)["saved"])
        for arguments in ({}, {"content": ""}, {"content": " \t\n "}):
            with self.subTest(arguments=arguments):
                rejected = self.mcp("handoff_save", error=True, **arguments)
                self.assertEqual(rejected["status"], "error")
                self.assertIn("content", rejected["error"].lower())
                preview = self.cli("handoff_load", "--no-consume")
                self.assert_handoff(preview, note)
                self.assertNotIn("result_id", preview)
        self.assert_handoff(self.mcp("handoff_load"), note)
        self.assertEqual(self.cli("handoff_load"), {"found": False, "handoff": None})

    def test_competing_session_hooks_and_tools_claim_only_one_copy(self) -> None:
        note = "This is the only pending handoff."
        self.cli("handoff_save", "--content", note)
        with ThreadPoolExecutor(6) as pool:
            jobs = [pool.submit(self.hook, host) for host in ("claude", "antigravity") * 2]
            jobs.append(pool.submit(self.cli, "handoff_load"))
            jobs.append(pool.submit(self.mcp, "handoff_load"))
            replies = [json.dumps(job.result()) for job in jobs]
        self.assertEqual(sum(note in reply for reply in replies), 1, replies)
        self.assertFalse(self.cli("status")["pending_handoff"])

    def test_session_excerpt_links_only_beyond_the_boundary(self) -> None:
        for host in ("claude", "antigravity"):
            for length in (4000, 4001):
                with self.subTest(host=host, length=length):
                    note = "a" * (length - 1) + "!"
                    self.cli("handoff_save", "--content", note)
                    rendered = json.dumps(self.hook(host))
                    self.assertIn(note[:4000], rendered)
                    match = re.search(r"result_id=([0-9a-f]{32})", rendered)
                    if length == 4000:
                        self.assertIsNone(match)
                        continue
                    if match is None:
                        self.fail(f"{host} did not link the {length}-character handoff")
                    self.assert_handoff(self.recover(match.group(1)), note)

    def test_direct_save_rejects_blank_and_nonstring_content(self) -> None:
        for arguments in ({}, {"content": None}, {"content": "\t \n"}):
            with self.subTest(arguments=arguments):
                response = run_state_tool("handoff_save", cwd=str(self.repo), data_dir=self.data, **arguments)
                self.assertEqual(response["status"], "error")
                self.assertIn("content", response["error"].lower())
                self.assertFalse(self.data.exists())

        db = StateDB(self.data)
        db.save_handoff(self.repo, "accepted", "Continue the review.")
        with self.assertRaisesRegex(ValueError, "content"):
            db.save_handoff(self.repo, "rejected", " ")
        pending = db.pop_handoff(self.repo)
        if pending is None:
            self.fail("The accepted handoff should remain pending after a rejected save")
        self.assertEqual(pending["conversation_id"], "accepted")
        self.assertIsNone(db.pop_handoff(self.repo))

    def test_tied_timestamps_use_newest_id_within_the_repository(self) -> None:
        other_repo = self.root / "other-repository"
        other_repo.mkdir()
        db = StateDB(self.data)
        db.save_handoff(self.repo, "first", "Older note.")
        db.save_handoff(self.repo, "second", "Newer note.")
        db.save_handoff(other_repo, "third", "Unrelated note.")
        with closing(sqlite3.connect(self.data / "state.sqlite")) as writer, writer:
            writer.execute("UPDATE handoffs SET created_at = 1")

        self.assertEqual(self.cli("handoff_load", "--no-consume")["handoff"]["conversation_id"], "second")
        self.assertEqual(self.mcp("handoff_load")["handoff"]["conversation_id"], "second")
        self.assertEqual(self.cli("handoff_load")["handoff"]["conversation_id"], "first")
        self.assertEqual(self.cli("handoff_load"), {"found": False, "handoff": None})
        unrelated = db.pop_handoff(other_repo)
        if unrelated is None:
            self.fail("The handoff in the other repository should remain pending")
        self.assertEqual(unrelated["conversation_id"], "third")

    def test_long_scrubbed_unicode_note_round_trips_beyond_ten_thousand_characters(self) -> None:
        prefix = 'Reprendre le dossier "資料" 📝.\n' * 440
        token = "_".join(("ghp", "aBCdef987GHiJK654lMNOpQRsTUvWxYZ"))
        tail = "\nFinal instruction: verify the closing entry."
        expected = prefix + "[REDACTED:github_token]" + tail
        self.assertGreater(len(prefix), 10000)
        self.assertTrue(self.mcp("handoff_save", content=prefix + token + tail)["saved"])
        response = self.cli("handoff_load")
        self.assertIs(response["found"], True)
        self.assertLessEqual(len(json.dumps(response, indent=2)), 5800)
        self.assert_handoff(self.recover(response["result_id"]), expected)
        self.assertEqual(self.cli("handoff_load"), {"found": False, "handoff": None})

    def test_both_session_starts_link_to_a_complete_long_handoff(self) -> None:
        note = "Resume the document review. " * 155 + "End of the saved handoff."
        self.assertGreater(len(note), 4000)
        (self.repo / "GOAL.md").write_text(
            "# Goal: " + "Long description. " * 100 + "\n<!-- ue:goal v1 -->\n"
            "**Current version:** 1.0\n**Status:** active\n**Phase:** build\n",
            encoding="utf-8",
        )
        for host in ("antigravity", "claude"):
            with self.subTest(host=host):
                base_output = self.hook(host)
                self.cli("handoff_save", "--content", note)
                full_report = self.cli("handoff_load", "--no-consume")
                self.assert_handoff(full_report, note)
                output = self.hook(host)
                if host == "antigravity":
                    context = output["injectSteps"][0]["systemMessage"]["systemMessage"]
                else:
                    self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "SessionStart")
                    context = output["hookSpecificOutput"]["additionalContext"]
                self.assertIn(note[:100], context)
                self.assertNotIn("End of the saved handoff.", context)
                self.assertIn("Active GOAL.md", context)
                self.assertLessEqual(len(context), 4600)
                match = re.search(r"anvil_state action=result_read result_id=([0-9a-f]{32})", context)
                if match is None:
                    self.fail(f"{host} did not link to the complete handoff: {context[-500:]}")
                self.assertEqual(self.recover(match.group(1)), full_report)
                self.assertEqual(self.hook(host), base_output)

    def test_failed_cli_spill_leaves_handoff_pending_for_retry(self) -> None:
        note = "Document the validation step. " * 240
        self.cli("handoff_save", "--content", note)
        obstruction = self.data / "spills"
        obstruction.write_text("ordinary file", encoding="utf-8")
        self.assertEqual(self.cli("handoff_load", error=True)["status"], "error")
        self.assertTrue(self.cli("status")["pending_handoff"])
        obstruction.unlink()
        repaired = self.cli("handoff_load")
        self.assert_handoff(self.recover(repaired["result_id"]), note)
        self.assertFalse(self.cli("status")["pending_handoff"])

    def test_failed_hook_spill_leaves_handoff_pending_for_retry(self) -> None:
        note = "Resume the document review. " * 155
        self.cli("handoff_save", "--content", note)
        obstruction = self.data / "spills"
        obstruction.write_text("ordinary file", encoding="utf-8")
        self.hook("antigravity")
        self.assertTrue(self.cli("status")["pending_handoff"])
        obstruction.unlink()
        self.assert_handoff(self.cli("handoff_load"), note)
        self.assertFalse(self.cli("status")["pending_handoff"])
