"""Zero-mock tests for UAT containment/EARS enforcement, real HTTP capture, ship, and market (REQ-006, REQ-007)."""
from __future__ import annotations

import http.server
import socketserver
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

from server.engines.market_audit import run_market_audit
from server.engines.quality import run_quality_check
from server.engines.security import run_security_scan
from server.engines.ship_engine import run_ship_tool
from server.engines.uat_ledger import run_uat_tool, verify_ears_traceability


class _EchoHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok": true, "path": "' + self.path.encode("utf-8") + b'"}')

    def log_message(self, format: str, *args: object) -> None:
        return


def _init_demo_repo(repo: Path) -> None:
    for gc in (["git", "init", "-b", "main"], ["git", "config", "user.email", "t@anvil.local"], ["git", "config", "user.name", "T"], ["git", "config", "commit.gpgsign", "false"]):
        subprocess.run(gc, cwd=repo, check=True, capture_output=True)
    (repo / "SPEC.md").write_text("- REQ-001: Health endpoint returns HTTP 200.\n", encoding="utf-8")
    (repo / "README.md").write_text("# Demo\n\nVersion 1.0.0\n\n```sh\npython3 -V\n```\n", encoding="utf-8")
    (repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
    (repo / "CHANGELOG.md").write_text("# Changelog\n", encoding="utf-8")
    (repo / "package.json").write_text('{"name":"demo","version":"1.0.0"}\n', encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=repo, check=True, capture_output=True)


class TestUatShipMarket(unittest.TestCase):
    def test_uat_enforces_containment_freshness_and_pass_only_ears(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, data_dir = Path(td), Path(td) / ".data"
            _init_demo_repo(repo)
            run_uat_tool("init", cwd=str(repo), data_dir=data_dir, title="Demo", journeys=["http"])

            # Missing & external (/etc/hosts) evidence MUST be refused mechanically
            self.assertEqual(run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="PASS", evidence_path="uat/evidence/nope.json")["status"], "error")
            self.assertEqual(run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="PASS", evidence_path="/etc/hosts")["status"], "error")
            self.assertEqual(run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="PASS", evidence_path="../etc/hosts")["status"], "error")

            # Real HTTP server capture + FAIL cannot satisfy EARS traceability or be reused for PASS
            srv = socketserver.TCPServer(("127.0.0.1", 0), _EchoHandler)
            port = srv.server_address[1]
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                cap1 = run_uat_tool("capture_http", cwd=str(repo), name="h1", url=f"http://127.0.0.1:{port}/health")
                self.assertEqual(cap1["http_status"], 200)
                run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="FAIL", evidence_path=cap1["evidence_path"], summary="fail", req_ids=["REQ-001"])
                self.assertEqual(verify_ears_traceability(repo)["status"], "fail")
                self.assertEqual(run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="PASS", evidence_path=cap1["evidence_path"])["status"], "error")

                run_uat_tool("record_fix", cwd=str(repo), check_id="U1", description="Fixed")
                time.sleep(0.05)
                cap2 = run_uat_tool("capture_http", cwd=str(repo), name="h2", url=f"http://127.0.0.1:{port}/health?v=2")
                self.assertEqual(run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="PASS", evidence_path=cap2["evidence_path"], summary="ok", req_ids=["REQ-001"])["status"], "ok")
            finally:
                srv.shutdown()
                srv.server_close()

            self.assertEqual(run_uat_tool("finalize", cwd=str(repo), data_dir=data_dir)["status"], "pass")
            self.assertTrue((repo / "uat" / "UAT-LOG.md").is_file())

    def test_ship_preflight_clean_room_and_market_audit(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, data_dir = Path(td), Path(td) / ".data"
            _init_demo_repo(repo)
            run_uat_tool("init", cwd=str(repo), data_dir=data_dir, title="Demo")
            ev = run_uat_tool("capture_cli", cwd=str(repo), name="pyv", command=["python3", "-V"])
            run_uat_tool("record_check", cwd=str(repo), check_id="U1", outcome="PASS", evidence_path=ev["evidence_path"], summary="REQ-001 ok", req_ids=["REQ-001"])
            run_uat_tool("finalize", cwd=str(repo), data_dir=data_dir)
            run_quality_check(cwd=str(repo), scope="full", data_dir=data_dir)
            run_security_scan(cwd=str(repo), include_tier1=False, data_dir=data_dir)

            self.assertEqual(run_ship_tool("preflight", cwd=str(repo), data_dir=data_dir, require_clean_git=False)["status"], "pass")
            self.assertEqual(run_ship_tool("clean_room_smoke", cwd=str(repo), data_dir=data_dir, smoke_command=["python3", "-V"])["status"], "pass")
            self.assertEqual(run_market_audit("audit", cwd=str(repo), data_dir=data_dir)["status"], "pass")
            (repo / "README.md").write_text("# Demo\nUse `--nonexistent-flag`.\n```sh\ntrue\n```\n", encoding="utf-8")
            self.assertEqual(run_market_audit("audit", cwd=str(repo), data_dir=data_dir)["status"], "fail")

    def test_cli_remainder_passes_child_flags_without_abbreviation_hijack(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo, data_dir = Path(td), Path(td) / ".data"
            subprocess.run(["git", "init", "-b", "main"], cwd=repo, check=True, capture_output=True)
            (repo / "probe.py").write_text("import sys\nassert '--check' in sys.argv\nprint('ok-flag')\n", encoding="utf-8")
            anvil_bin = str(Path(__file__).resolve().parent.parent / "bin" / "anvil")
            p = subprocess.run([anvil_bin, "--cwd", str(repo), "--data-dir", str(data_dir), "uat", "capture_cli", "--name", "flag-pass", "--cmd-args", "python3", "probe.py", "--check"], capture_output=True, text=True, check=False)
            self.assertEqual(p.returncode, 0, f"CLI failed: {p.stderr}")
            self.assertIn("ok-flag", p.stdout)


if __name__ == "__main__":
    unittest.main()
