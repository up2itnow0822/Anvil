"""Exercise UAT parity through the real CLI, stdio MCP server, Git and HTTP."""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ["REQ-101", "REQ-102"]


class _CaptureHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        pass

    def do_POST(self) -> None:
        content = self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")
        receipt = json.dumps({"body": content, "header": self.headers.get("X-Workflow")}).encode()
        self.send_response(201)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(receipt)

    def do_GET(self) -> None:
        if self.path == "/slow":
            # The server has received the request but gives the client time to time out.
            threading.Event().wait(2)
        with suppress(OSError):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ready")


class TestUatParity(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.repo = base / "project"
        self.repo.mkdir()
        home = base / "home"
        home.mkdir()
        self.env = {
            "HOME": str(home),
            "PATH": os.defpath,
            "GIT_CONFIG_NOSYSTEM": "1",
            "PYTHONPATH": str(ROOT),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.data = str(base / "data")
        (self.repo / "SPEC.md").write_text(
            "REQ-101 The request is accepted.\nREQ-102 The request is captured.\n", encoding="utf-8",
        )
        for args in (
            ["init", "-q"],
            ["add", "SPEC.md"],
            ["-c", "user.email=uat@example.invalid", "-c", "user.name=UAT", "commit", "-qm", "Add specification"],
        ):
            subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True, capture_output=True, timeout=10)

    def _run(self, module: str, *args: str, stdin: str = "", expected_exit: int = 0) -> str:
        proc = subprocess.run(
            [sys.executable, "-m", module, "--data-dir", self.data, *args],
            cwd=self.repo, env=self.env, input=stdin, capture_output=True, text=True, timeout=12, check=False,
        )
        self.assertEqual(proc.returncode, expected_exit, proc.stderr + proc.stdout)
        return proc.stdout

    def _cli(self, action: str, *args: str, expected_exit: int = 0) -> dict[str, Any]:
        return json.loads(self._run("server.cli", "uat", action, *args, expected_exit=expected_exit))

    def _mcp(self, action: str, **arguments: Any) -> dict[str, Any]:
        requests = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "uat-parity-test", "version": "1.0"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {"id": 3, "method": "tools/call", "params": {
                "name": "anvil_uat", "arguments": dict(arguments, action=action),
            }},
        ]
        stdin = "".join(json.dumps(dict(request, jsonrpc="2.0")) + "\n" for request in requests)
        frames = [json.loads(line) for line in self._run("server.mcp_server", stdin=stdin).splitlines()]
        self.assertEqual([frame.get("id") for frame in frames], [1, 2, 3], frames)
        tools = {tool["name"]: tool["inputSchema"]["properties"] for tool in frames[1]["result"]["tools"]}
        self.assertLessEqual(set(arguments), set(tools["anvil_uat"]))
        self.assertNotIn("error", frames[2], frames[2])
        return frames[2]["result"]["structuredContent"]

    def test_revalidation_has_no_log_side_effects(self) -> None:
        self._cli("init")
        capture = self._cli("capture_cli", "--cmd-args", sys.executable, "-c", "print('ready')")
        self._mcp("record_check", check_id="ready", evidence_path=capture["evidence_path"],
                  req_ids=REQUIREMENTS, outcome="PASS")
        for result in [self._cli("revalidate"), self._mcp("revalidate")]:
            self.assertEqual(result["status"], "pass", result)
            self.assertFalse(result["log_written"])
            self.assertIsNone(result["log_path"])
            self.assertEqual(result["ears"]["uncovered"], [])
        log = self.repo / "uat/UAT-LOG.md"
        self.assertFalse(log.exists())
        self.assertTrue(self._cli("finalize")["log_written"])
        original = log.read_bytes()
        (self.repo / capture["evidence_path"]).unlink()
        self.assertEqual(self._cli("revalidate", expected_exit=1)["status"], "fail")
        self.assertEqual(self._mcp("revalidate")["missing_evidence"], ["ready"])
        self.assertEqual(log.read_bytes(), original)

    def _json(self, path: str) -> dict[str, Any]:
        return json.loads((self.repo / path).read_text(encoding="utf-8"))

    def _serve(self, handler=_CaptureHandler) -> str:
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_port}"

    def test_journeys_and_requirement_ids_reach_the_ledger(self) -> None:
        journeys = ["install", "first run"]
        for initialize in (
            lambda: self._cli("init", "--title", "Demo", "--journeys", *journeys),
            lambda: self._mcp("init", title="Demo", journeys=journeys),
        ):
            result = initialize()
            self.assertEqual(result["status"], "ok", result)
            ledger = self._json(result["ledger_path"])
            self.assertEqual((ledger["title"], ledger["journeys"]), ("Demo", journeys))

        command = [sys.executable, "-c", "import sys; print(sys.argv[1])", "--check"]
        captured = self._cli("capture_cli", "--cmd-args", *command)
        self.assertEqual(captured["stdout_preview"].strip(), "--check")
        for surface, recorded in (
            ("CLI", self._cli(
                "record_check", "--check-id", "cli", "--outcome", "PASS",
                "--evidence-path", captured["evidence_path"], "--req-ids", *REQUIREMENTS,
            )),
            ("MCP", self._mcp(
                "record_check", check_id="mcp", outcome="PASS",
                evidence_path=captured["evidence_path"], req_ids=REQUIREMENTS,
            )),
        ):
            self.assertEqual(recorded["status"], "ok", (surface, recorded))
            self.assertEqual(recorded["check"]["req_ids"], REQUIREMENTS)
        cli_ears, mcp_ears = self._cli("verify_ears"), self._mcp("verify_ears")
        self.assertEqual(cli_ears, mcp_ears)
        self.assertEqual(cli_ears["status"], "pass", cli_ears)
        self.assertEqual(cli_ears["covered"], dict.fromkeys(REQUIREMENTS, ["uat:cli", "uat:mcp"]))

    def test_same_name_http_captures_keep_their_individual_responses(self) -> None:
        url = self._serve()

        def capture(number):
            return self._cli("capture_http", "--name", "signup", "--method", "POST", "--url", url,
                             "--body", str(number))

        with ThreadPoolExecutor(6) as pool:
            captures = list(pool.map(capture, range(12)))
        self.assertEqual(len({c["evidence_path"] for c in captures}), len(captures))
        for number, entry in enumerate(captures):
            record = self._json(entry["evidence_path"])
            self.assertEqual(json.loads(record["body"])["body"], str(number))

    def test_http_capture_started_before_fix_remains_stale_after_response(self) -> None:
        self._cli("init")
        arrived = threading.Event()
        release = threading.Event()

        class HeldRequest(_CaptureHandler):
            def do_GET(self) -> None:
                arrived.set()
                if release.wait(10):
                    super().do_GET()
                else:
                    self.send_error(503)

        url = self._serve(HeldRequest)
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self._cli, "capture_http", "--url", url)
            try:
                self.assertTrue(arrived.wait(8), "HTTP request never reached the barrier")
                self._cli("record_fix", "--check-id", "ready", "--description", "Restarted service")
            finally:
                release.set()
            captured = pending.result(timeout=10)
        evidence = captured["evidence_path"]
        self.assertEqual(self._json(evidence)["http_status"], 200)
        recorded = self._cli("record_check", "--check-id", "ready", "--outcome", "FAIL",
                             "--evidence-path", evidence)
        self.assertEqual(recorded["check"]["outcome"], "FAIL")
        ledger = self.repo / "uat/ledger.json"
        before = ledger.read_bytes()
        refused = self._cli("record_check", "--check-id", "different", "--outcome", "PASS",
                            "--evidence-path", evidence, expected_exit=1)
        self.assertRegex(refused["error"].lower(), r"fresh|predate|stale")
        self.assertEqual(ledger.read_bytes(), before)
        fresh = self._cli("capture_http", "--url", url)
        self._cli("record_check", "--check-id", "ready", "--outcome", "PASS", "--evidence-path",
                  fresh["evidence_path"], "--req-ids", *REQUIREMENTS)
        self.assertEqual(self._cli("revalidate")["status"], "pass")

    def test_http_request_options_and_timeout(self) -> None:
        url = self._serve()
        body = '{"unit": "café"}'
        headers = {"Content-Type": "application/json", "X-Workflow": "parity"}
        for capture in (
            self._cli("capture_http", "--url", url, "--method", "POST",
                      "--headers", json.dumps(headers), "--body", body, "--timeout", "5"),
            self._mcp("capture_http", url=url, method="POST", headers=headers, body=body, timeout=5),
        ):
            self.assertEqual(capture["http_status"], 201, capture)
            evidence = self._json(capture["evidence_path"])
            self.assertEqual(evidence["method"], "POST")
            self.assertEqual(json.loads(evidence["body"]), {"body": body, "header": "parity"})

        slow = url + "/slow"
        for timed_out in (
            self._cli("capture_http", "--url", slow, "--timeout", "1", expected_exit=1),
            self._mcp("capture_http", url=slow, timeout=1),
        ):
            self.assertEqual(timed_out["status"], "error", timed_out)
            self.assertEqual(timed_out["http_status"], 0)
            self.assertIn("timed out", self._json(timed_out["evidence_path"])["error"].lower())

    def test_omitted_and_explicit_defaults(self) -> None:
        expected_journeys = ["core-end-to-end"]
        expected_title = self.repo.name
        for initialize in (
            lambda: self._cli("init"),
            lambda: self._mcp("init"),
            lambda: self._mcp("init", title="", journeys=[]),
            lambda: self._cli("init", "--title", expected_title, "--journeys", *expected_journeys),
            lambda: self._mcp("init", title=expected_title, journeys=expected_journeys),
        ):
            initialized = initialize()
            ledger = self._json(initialized["ledger_path"])
            self.assertEqual((ledger["title"], ledger["journeys"]), (expected_title, expected_journeys))

        url = self._serve()
        for captured in (
            self._cli("capture_http", "--url", url),
            self._mcp("capture_http", url=url),
            self._cli("capture_http", "--url", url, "--method", "GET", "--name", "http", "--timeout", "15"),
            self._mcp("capture_http", url=url, method="GET", name="http", timeout=15),
        ):
            self.assertEqual(captured["http_status"], 200, captured)
            self.assertTrue(Path(captured["evidence_path"]).name.startswith("http-http-"))
            self.assertEqual(self._json(captured["evidence_path"])["method"], "GET")

        path = captured["evidence_path"]
        for recorded in (
            self._cli("record_check", "--check-id", "cli", "--evidence-path", path),
            self._mcp("record_check", check_id="mcp", evidence_path=path),
            self._cli("record_check", "--check-id", "explicit", "--evidence-path", path,
                      "--outcome", "FAIL", "--journey", "default"),
        ):
            check = recorded["check"]
            self.assertEqual((check["outcome"], check["journey"], check["req_ids"]), ("FAIL", "default", []))
