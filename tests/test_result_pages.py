"""Recover complete oversized reports over HTTP, stdio and CLI (REQ-017)."""
from __future__ import annotations

import http.client
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Optional

from server.common import MAX_RESPONSE_CHARS, cap_payload
from server.mcp_http import create_http_server


ROOT = Path(__file__).resolve().parents[1]
TEST_TOKEN = "fixture-token"


class TestResultPages(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name).resolve()
        self.data = self.root / "data"
        self.data.mkdir()
        self.env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)

    @contextmanager
    def http_server(self) -> Iterator[int]:
        with create_http_server(port=0, data_dir=str(self.data), auth_token=TEST_TOKEN) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                yield server.server_port
            finally:
                server.shutdown()
                worker.join(timeout=5)

    def request(self, name: str, arguments: dict) -> str:
        return json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": name, "arguments": arguments,
        }})

    def http(self, port: int, name: str, arguments: dict) -> dict:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            conn.request("POST", "/mcp", body=self.request(name, arguments),
                         headers={"Authorization": "Bearer " + TEST_TOKEN})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            return self.structured(json.loads(response.read())["result"])
        finally:
            conn.close()

    def structured(self, envelope: dict) -> dict:
        result = envelope["structuredContent"]
        self.assertEqual(json.loads(envelope["content"][0]["text"]), result)
        self.assertIs(envelope["isError"], result.get("status") == "error")
        return result

    def stdio(self, **kwargs) -> dict:
        request = self.request("anvil_state", dict(kwargs, action="result_read"))
        proc = self.process(sys.executable, "-B", "-m", "server.mcp_server", "--data-dir", str(self.data),
                            input_text=request + "\n")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return self.structured(json.loads(proc.stdout)["result"])

    def process(self, *args: str, input_text: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run(args, cwd=ROOT, env=self.env, input=input_text,
                              capture_output=True, encoding="utf-8", timeout=15)

    def cli(self, *options: str, data: Optional[Path] = None, success: bool = True) -> dict:
        proc = self.process(sys.executable, "-B", "-m", "server.cli", "--data-dir", str(data or self.data),
                            "state", "result_read", *options)
        self.assertEqual(proc.returncode, 0 if success else 1, proc.stdout + proc.stderr)
        return json.loads(proc.stdout)

    def git(self, repo: Path, *args: str) -> str:
        proc = self.process("git", "-C", str(repo), *args)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def assert_preview(self, preview: dict) -> str:
        self.assertLessEqual(len(json.dumps(preview, indent=2)), MAX_RESPONSE_CHARS)
        self.assertIn("result_id", preview)
        self.assertRegex(preview["result_id"], r"\A[0-9a-f]{32}\Z")
        self.assertIn("result_read", json.dumps(preview))
        self.assertTrue(Path(preview["_spilled_full_output"]).is_file())
        return preview["result_id"]

    def assert_page(self, page: dict, offset: int) -> None:
        self.assertEqual(page["status"], "ok", page)
        self.assertEqual(page["offset"], offset, page)
        self.assertTrue(page["chunk"].isascii())
        self.assertLessEqual(len(json.dumps(page, indent=2)), MAX_RESPONSE_CHARS)
        self.assertNotIn("_spilled_full_output", page)
        end = page["offset"] + len(page["chunk"])
        self.assertLessEqual(end, page["total_bytes"])
        self.assertEqual(page["next_offset"], end if end < page["total_bytes"] else None)

    def test_remote_changelog_reassembles_all_50_commits_after_restart(self) -> None:
        repo = self.root / "project"
        repo.mkdir()
        self.git(repo, "init", "-q")
        self.git(repo, "config", "user.name", "Fixture")
        self.git(repo, "config", "user.email", "fixture@example.invalid")
        self.git(repo, "config", "commit.gpgsign", "false")
        self.git(repo, "commit", "--allow-empty", "-qm", "initial")
        base = self.git(repo, "rev-parse", "HEAD")
        subjects = [f'feat: document journal export update {index:02} – 資料 "🧾" \\ café and données du reçu'
                    for index in range(50)]
        for subject in subjects:
            self.git(repo, "commit", "--allow-empty", "-qm", subject)

        with self.http_server() as port:
            preview = self.http(port, "anvil_ship", {"action": "changelog", "cwd": str(repo), "since": base})
            result_id = self.assert_preview(preview)
            self.assertTrue(preview["markdown_truncated"])
            self.assertEqual(preview["commit_count"], 50)
            read = {"action": "result_read", "result_id": result_id}
            first = self.http(port, "anvil_state", read)
        self.assert_page(first, 0)
        self.assertIsNotNone(first["next_offset"])
        self.assertEqual(self.stdio(result_id=result_id), first)
        self.assertEqual(self.cli("--result-id", result_id), first)

        chunks = [first["chunk"]]
        offset = first["next_offset"]
        cli_second = self.cli("--result-id", result_id, "--offset", str(offset))
        with self.http_server() as port:
            while offset is not None:
                page = self.http(port, "anvil_state", dict(read, offset=offset))
                self.assert_page(page, offset)
                self.assertEqual(page["total_bytes"], first["total_bytes"])
                self.assertGreater(len(page["chunk"]), 0)
                if offset == first["next_offset"]:
                    self.assertEqual(page, cli_second)
                chunks.append(page["chunk"])
                offset = page["next_offset"]

        recovered = "".join(chunks).encode("ascii")
        path = Path(preview["_spilled_full_output"])
        self.assertEqual(recovered, path.read_bytes())
        self.assertEqual(len(recovered), first["total_bytes"])
        full = json.loads(recovered)
        self.assertEqual(full["commit_count"], 50)
        self.assertEqual(full["since_sha"], base)
        self.assertEqual(full["head_sha"], self.git(repo, "rev-parse", "HEAD"))
        self.assertCountEqual([line.split(" ", 2)[-1] for line in full["markdown"].splitlines()
                               if line.startswith("- ")], subjects)
        self.assertEqual(list((self.data / "spills").iterdir()), [path])

    def test_all_preview_types_keep_the_local_result_and_result_id(self) -> None:
        content = "🧾\\\"\n\x00" * 350
        payloads = [
            {"results": list(range(2000))},
            {"status": "error", "error": content},
            {"status": "ok", "open_feedback_count": 23, "open_feedback": [{"id": 4, "evidence": content}],
             "receipts": {"plan": {"summary": content}}},
            {"items": [{"id": 4, "evidence": content}, {"id": 3, "evidence": "older"}], "next_before_id": None},
            {"status": "ok", "markdown": content, "commit_count": 50},
        ]
        seen = set()
        for report in payloads:
            with self.subTest(keys=list(report)):
                preview = cap_payload(report, self.data)
                result_id = self.assert_preview(preview)
                seen.add(result_id)
                path = Path(preview["_spilled_full_output"])
                self.assertEqual(json.loads(path.read_bytes()), report)
                if os.name == "posix":
                    self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
                page = self.stdio(result_id=result_id, offset=9)
                self.assert_page(page, 9)
                self.assertEqual(page["chunk"].encode("ascii"), path.read_bytes()[9:9 + len(page["chunk"])])
                if report.get("status") == "error":
                    self.assertEqual(preview["status"], "error")
                    self.assertTrue(preview["error"])
        self.assertEqual(len(seen), len(payloads))
        self.assertEqual(len(list((self.data / "spills").iterdir())), len(payloads))
        self.assertFalse((self.data / "state.sqlite").exists())
        small = {"status": "ok", "markdown": "- Fix label", "commit_count": 1}
        self.assertEqual(cap_payload(small, self.data), small)

    def test_manual_receipt_status_cannot_overflow_the_summary(self) -> None:
        for status in ("🧾" * 1000, "x" * 6500):
            with self.subTest(length=len(status)):
                self.check_status_round_trip(status)

    def check_status_round_trip(self, status: str) -> None:
        proc = self.process(sys.executable, "-B", "-m", "server.cli", "--data-dir", str(self.data),
                            "state", "record_receipt", "--stage", "custom", "--status", status)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        preview = json.loads(proc.stdout)
        result_id = self.assert_preview(preview)
        self.assertTrue(preview["status_truncated"])
        self.assertEqual(preview["status"], "truncated")
        chunks = []
        offset = 0
        while offset is not None:
            page = self.stdio(result_id=result_id, offset=offset)
            self.assert_page(page, offset)
            chunks.append(page["chunk"])
            offset = page["next_offset"]
        self.assertEqual(json.loads("".join(chunks))["status"], status)

    def test_remote_reference_survives_a_local_path_larger_than_the_budget(self) -> None:
        unusual_data = self.data / ("日" * 36) / ("🧾" * 28)
        unusual_data.mkdir(parents=True)
        report = {"status": "ok", "markdown": "- Update labels\n" * 700, "commit_count": 700}
        preview = cap_payload(report, unusual_data, max_chars=512)
        self.assertLessEqual(len(json.dumps(preview, indent=2)), 512)
        self.assertNotIn("_spilled_full_output", preview)
        self.assertTrue(preview["markdown_truncated"])
        self.assertRegex(preview["result_id"], r"\A[0-9a-f]{32}\Z")
        page = self.cli("--result-id", preview["result_id"], data=unusual_data)
        self.assert_page(page, 0)
        path, = (unusual_data / "spills").iterdir()
        self.assertEqual(page["chunk"].encode("ascii"), path.read_bytes()[:len(page["chunk"])])
        self.assertEqual(json.loads(path.read_bytes()), report)

    def test_escape_heavy_chunks_and_invalid_offsets_and_ids(self) -> None:
        preview = cap_payload({"details": '\\"' * 1700 + '資料🧾\t\x7f' * 200}, self.data)
        result_id = self.assert_preview(preview)
        path = Path(preview["_spilled_full_output"])
        eof = path.stat().st_size
        with self.http_server() as port:
            endpoint = {"action": "result_read", "result_id": result_id}
            offset = 0
            chunks = []
            while offset is not None:
                page = self.http(port, "anvil_state", dict(endpoint, offset=offset))
                self.assert_page(page, offset)
                self.assertGreater(len(page["chunk"]), 0)
                chunks.append(page["chunk"])
                offset = page["next_offset"]
            self.assertEqual("".join(chunks).encode("ascii"), path.read_bytes())
            terminal = self.http(port, "anvil_state", dict(endpoint, offset=eof))
            self.assert_page(terminal, eof)
            self.assertEqual(terminal["chunk"], "")
            for invalid, expected in [({"offset": -1}, "offset"), ({"offset": True}, "offset"),
                                      ({"offset": 0.5}, "offset"), ({"offset": eof + 1}, "offset"),
                                      ({"result_id": "../report.json"}, "result_id"),
                                      ({"result_id": str(path)}, "result_id"),
                                      ({"result_id": "A" * 32}, "result_id"),
                                      ({"result_id": result_id + "\n"}, "result_id"),
                                      ({"result_id": "0" * 32}, "unavailable")]:
                with self.subTest(invalid=invalid):
                    error = self.http(port, "anvil_state", dict(endpoint, **invalid))
                    self.assertEqual(error["status"], "error")
                    self.assertIn(expected, error["error"].lower())
                    self.assertNotIn("chunk", error)
        self.assertIn("result_id", self.stdio()["error"])
        other = self.root / "other profile"
        result = self.cli("--result-id", result_id, data=other, success=False)
        self.assertIn("unavailable", result["error"].lower())
        self.assertFalse((other / "state.sqlite").exists())
        self.assertFalse((other / "spills").exists())
        self.assertFalse((self.data / "state.sqlite").exists())

    @unittest.skipUnless(os.name == "posix", "requires unprivileged link and FIFO fixtures")
    def test_links_directories_and_special_files_are_refused(self) -> None:
        preview = cap_payload({"details": "lorem ipsum " * 500}, self.data)
        result_id = self.assert_preview(preview)
        path = Path(preview["_spilled_full_output"])
        outside = self.root / "outside.json"
        outside.write_text('{"private": "fixture outside content"}', encoding="ascii")
        outside.chmod(0o600)
        path.unlink()
        path.symlink_to(outside)
        self.assertEqual(self.stdio(result_id=result_id)["status"], "error")
        path.unlink()
        os.link(outside, path)
        self.assertEqual(self.stdio(result_id=result_id)["status"], "error")
        path.unlink()
        os.mkfifo(path, mode=0o600)
        self.assertEqual(self.stdio(result_id=result_id)["status"], "error")
        path.unlink()
        path.mkdir()
        self.assertEqual(self.stdio(result_id=result_id)["status"], "error")
        path.rmdir()

        spill_dir = path.parent
        original = spill_dir.rename(self.root / "moved-spills")
        (original / path.name).write_text('{"other": "fixture other profile"}', encoding="ascii")
        spill_dir.symlink_to(original, target_is_directory=True)
        self.assertEqual(self.stdio(result_id=result_id)["status"], "error")
        with self.assertRaises((ValueError, OSError)):
            cap_payload({"details": "x" * 7000}, self.data)
        self.assertEqual(len(list(original.iterdir())), 1)
