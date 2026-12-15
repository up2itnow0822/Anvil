"""Exercise the seven-stage workflow on one real CLI and HTTP product (REQ-007)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any


ANVIL = Path(__file__).resolve().parents[1] / "bin/anvil"
APP = '''import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from units import kibibytes


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        value = int(self.path.removeprefix("/bytes/"))
        body = json.dumps(kibibytes(value)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)


parser = argparse.ArgumentParser()
mode = parser.add_mutually_exclusive_group(required=True)
mode.add_argument("--bytes", type=int)
mode.add_argument("--serve-once", type=Path)
args = parser.parse_args()
if args.serve_once:
    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        server.timeout = 15
        port_file = args.serve_once.with_suffix(".tmp")
        port_file.write_text(str(server.server_port))
        port_file.replace(args.serve_once)
        server.handle_request()
else:
    print(json.dumps(kibibytes(args.bytes)))
'''


class TestLifecycleAcceptance(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory(prefix="anvil lifecycle ")
        self.addCleanup(temporary.cleanup)
        workspace = Path(temporary.name).resolve()
        self.repo = workspace / "byte meter"
        self.repo.mkdir()
        self.data = workspace / "state"
        home = workspace / "home"
        home.mkdir()
        self.env = {
            "HOME": str(home), "PATH": "/usr/bin:/bin", "ANVIL_PYTHON": sys.executable,
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "ANVIL_SKIP_LIVE_GH": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Lifecycle Test")
        self.git("config", "user.email", "lifecycle@example.invalid")
        self.write("units.py", "def kibibytes(size):\n    return {'KiB': size / 1024}\n")
        self.commit("Add a byte conversion library")

    def git(self, *args: str) -> str:
        result = subprocess.run(
            ["git", *args], cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=10, check=True,
        )
        return result.stdout.strip()

    def write(self, name: str, text: str) -> None:
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def commit(self, message: str) -> str:
        self.git("add", ".")
        self.git("-c", "commit.gpgsign=false", "commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def cli(self, *args: str, exit_code: int = 0) -> dict[str, Any]:
        result = subprocess.run(
            [str(ANVIL), "--data-dir", str(self.data), *args], cwd=self.repo, env=self.env,
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(result.returncode, exit_code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def build(self) -> str:
        overview = self.cli("map")
        self.assertEqual([entry["file"] for entry in overview["map"]], ["units.py"])
        task = "Launch a byte converter over CLI and HTTP"
        self.assertEqual(self.cli("state", "classify", "--task", task)["track"], "Full")
        plan = self.cli("state", "record_receipt", "--stage", "plan", "--summary", task)
        self.assertEqual(self.cli("state", "status")["receipts"]["plan"]["digest"], plan["digest"])

        self.write("app.py", APP)
        self.write("SPEC.md", "- REQ-CLI: Convert bytes to KiB.\n- REQ-HTTP: Return KiB as JSON.\n")
        self.write("README.md", "# Byte Meter\nVersion 1.0.0\n\n```sh\npython3 app.py --bytes 1536\n```\n")
        self.write(".agents/product-marketing.md", "Use the same conversion in the CLI and HTTP server.\n")
        self.write("pyproject.toml", '[project]\nname = "byte-meter"\nversion = "1.0.0"\n')
        self.write("CHANGELOG.md", "# 1.0.0\nAdded CLI and HTTP conversions.\n")
        self.write("LICENSE", "For local testing only.\n")
        return self.commit("Expose the converter through the CLI and HTTP")

    def capture_http(self) -> dict[str, Any]:
        ready = self.repo.parent / "port"
        with subprocess.Popen(
            [sys.executable, "app.py", "--serve-once", str(ready)], cwd=self.repo, env=self.env,
            stderr=subprocess.PIPE, text=True,
        ) as service:
            try:
                deadline = time.monotonic() + 10
                while service.poll() is None and time.monotonic() < deadline:
                    if ready.exists():
                        url = f"http://127.0.0.1:{int(ready.read_text())}/bytes/3584"
                        capture = self.cli("uat", "capture_http", "--name", "endpoint", "--url", url)
                        _, stderr = service.communicate(timeout=5)
                        self.assertEqual(service.returncode, 0, stderr)
                        return capture
                    time.sleep(0.02)
                if service.poll() is None:
                    self.fail("Timed out waiting for the converter to announce its loopback port")
                self.fail(service.communicate(timeout=5)[1])
            finally:
                if service.poll() is None:
                    service.terminate()

    def record(self, journey: str, capture: dict[str, Any]) -> None:
        evidence = capture["evidence_path"]
        digest = hashlib.sha256((self.repo / evidence).read_bytes()).hexdigest()
        self.assertEqual(capture["sha256"], digest)
        result = self.cli(
            "uat", "record_check", "--check-id", journey, "--journey", journey, "--outcome", "PASS",
            "--evidence-path", evidence, "--req-ids", f"REQ-{journey}",
        )
        self.assertEqual(result["check"]["evidence_sha256"], digest)

    def accept(self, head: str) -> str:
        self.cli("uat", "init", "--title", "Byte Meter", "--journeys", "CLI", "HTTP")
        cli = self.cli("uat", "capture_cli", "--cmd-args", sys.executable, "app.py", "--bytes", "1536")
        self.assertEqual(cli["exit_code"], 0)
        self.assertEqual(json.loads(cli["stdout_preview"]), {"KiB": 1.5})
        self.record("CLI", cli)
        self.assertEqual(self.cli("uat", "verify_ears", exit_code=1)["uncovered"], ["REQ-HTTP"])
        http = self.capture_http()
        self.assertEqual(http["http_status"], 200)
        self.assertEqual(json.loads(http["body_preview"]), {"KiB": 3.5})
        self.record("HTTP", http)
        final = self.cli("uat", "finalize")
        self.assertEqual((final["status"], final["head_sha"], final["checks_passed"]), ("pass", head, 2))
        self.assertEqual(final["ears"]["covered"], {"REQ-CLI": ["uat:CLI"], "REQ-HTTP": ["uat:HTTP"]})
        return self.commit("Record the two verified journeys")

    def test_deliver_and_retrieve_a_lesson(self) -> None:
        product = self.build()
        release = self.accept(product)
        self.assertEqual(self.git("status", "--porcelain"), "")
        for args in (("quality", "--scope", "full"), ("security", "--no-tier1")):
            result = self.cli(*args)
            self.assertEqual((result["status"], result["head_sha"]), ("pass", release), result)

        preflight = self.cli("ship", "preflight")
        self.assertEqual((preflight["status"], preflight["head_sha"]), ("pass", release))
        self.assertEqual(len(preflight["checks"]), 6)
        self.assertTrue(all(check["pass"] for check in preflight["checks"]), preflight)
        smoke = self.cli("ship", "clean_room_smoke", "--smoke-cmd", sys.executable, "app.py", "--bytes", "4096")
        self.assertEqual(json.loads(smoke["stdout_tail"]), {"KiB": 4.0})
        market = self.cli("market", "audit")
        self.assertEqual((market["status"], market["head_sha"]), ("pass", release), market)
        self.assertTrue(market["has_marketing_spine"])
        receipts = self.cli("state", "status")["receipts"]
        self.assertEqual(receipts["ship"]["digest"], preflight["receipt_digest"])
        self.assertEqual(receipts["market"]["digest"], market["receipt_digest"])
        self.assertEqual(self.git("status", "--porcelain"), "")

        lesson = "Use one kibibyte conversion for both interfaces and verify fractional results."
        saved = self.cli("state", "solution_add", "--title", "Consistent units", "--body", lesson)
        path = Path(saved["file_path"])
        self.assertEqual(path.parent, Path("docs/solutions"))
        self.assertIn(lesson, (self.repo / path).read_text(encoding="utf-8"))
        found = self.cli("state", "solution_search", "--query", "fractional")["matches"]
        self.assertEqual([(m["id"], m["excerpt"]) for m in found], [(saved["id"], lesson)])
