"""Check POSIX host selection and installed declarations through the public launchers."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
HOSTS = {
    "antigravity": (".gemini/config/plugins/anvil", ".gemini/antigravity/plugin_data/anvil"),
    "claude": (".claude/plugins/local/anvil", ".claude/plugin_data/anvil"),
    "cursor": (".cursor/plugins/anvil", ".cursor/plugin_data/anvil"),
}
EVENTS = {
    "antigravity": ["session-start", "pre-invocation", "pre-tool-use", "post-tool-use", "stop"],
    "claude": ["session-start", "pre-tool-use", "post-tool-use", "stop"],
    "cursor": ["pre-tool-use", "post-tool-use"],
}
ADAPTERS = {
    "claude": (".mcp.json", "hooks/hooks.json"),
    "cursor": ("mcp.json", "platform/cursor/hooks.json"),
}


class TestInstalledHosts(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="anvil host ")
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve()
        self.home = self.workspace / "home with spaces"
        self.home.mkdir()
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "ANVIL_PYTHON": sys.executable}

    def command(self, *args: str, expected: int = 0) -> dict[str, Any]:
        proc = subprocess.run(args, cwd=self.workspace, env=self.env, capture_output=True, text=True, timeout=30)
        self.assertEqual(proc.returncode, expected, proc.stdout + proc.stderr)
        # Successful installations also print an activation message after the JSON report.
        return json.JSONDecoder().raw_decode(proc.stdout.lstrip())[0]

    def installer(self, host: str, *args: str, source: Path = ROOT, expected: int = 0) -> dict[str, Any]:
        return self.command("/bin/sh", str(source / "scripts/install.sh"), "--target", host, *args, expected=expected)

    def direct_mcp(self, root: Path) -> dict[str, Any]:
        requests = [
            {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {},
             "clientInfo": {"name": "installed-host-test", "version": "1"}}},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {"name": "anvil_doctor", "arguments": {}}},
        ]
        proc = subprocess.run(
            [str(root / "scripts/run-mcp.sh")], cwd=self.workspace, env=self.env,
            input="".join(json.dumps(dict(r, jsonrpc="2.0")) + "\n" for r in requests),
            capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        frames = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["id"] for r in frames], [1, 2])
        return frames[1]["result"]["structuredContent"]

    def assert_healthy(self, report: dict[str, Any], host: str) -> None:
        self.assertEqual((report["status"], report["distribution"], report.get("host")), ("pass", "full", host))
        self.assertTrue(report["invariants"]["pass"], report)
        self.assertEqual(report["mcp_handshake"]["tool_count"], 8)
        cases = report["hooks_contract"]["cases"]
        self.assertCountEqual([case["event"] for case in cases], EVENTS[host])
        self.assertTrue(all(case["pass"] for case in cases), cases)

    def assert_invalid(self, report: dict[str, Any], host: str, path: str) -> None:
        self.assertEqual((report["status"], report["host"]), ("fail", host))
        self.assertFalse(report["invariants"]["pass"], report)
        self.assertIn(path, "\n".join(report["invariants"]["issues"]))

    def test_staged_installed_and_direct_doctor_select_the_same_host(self) -> None:
        for host, (install, data) in HOSTS.items():
            with self.subTest(host=host):
                staged = self.installer(host, "--install", "--doctor")
                self.assert_healthy(staged, host)
                self.assertNotEqual(Path(staged["plugin_root"]).resolve(), self.home / install)
                installed = self.installer(host, "--doctor-only")
                cli = str(self.home / install / "bin/anvil")
                direct = self.command(cli, "doctor")
                for report in (installed, direct, self.direct_mcp(self.home / install)):
                    self.assert_healthy(report, host)
                    self.assertEqual(Path(report["plugin_root"]).resolve(), self.home / install)
                    self.assertEqual(Path(report["data_dir"]).resolve(), self.home / data)
                override = self.workspace / f"{host} alternate data"
                alternate = self.command(cli, "doctor", "--data-dir", str(override))
                self.assert_healthy(alternate, host)
                self.assertEqual(Path(alternate["data_dir"]).resolve(), override)

    def test_reject_damaged_host_declarations_and_recover(self) -> None:
        for host, (mcp, hooks) in ADAPTERS.items():
            dest = self.home / HOSTS[host][0]
            self.installer(host, "--install", "--doctor")
            config = json.loads((dest / mcp).read_text(encoding="utf-8"))
            wrong_data = self.workspace / "wrong data"
            config["mcpServers"]["anvil"]["args"][-1] = str(wrong_data)
            bad_hooks = (dest / hooks).read_bytes().replace(b"run-hook.sh", b"missing-hook.sh", 1)
            for relative, broken in ((mcp, json.dumps(config).encode()), (hooks, bad_hooks)):
                with self.subTest(host=host, component=relative):
                    path = dest / relative
                    original = path.read_bytes()
                    self.assertNotEqual(original, broken)
                    try:
                        path.write_bytes(broken)
                        report = self.installer(host, "--doctor-only", expected=1)
                        self.assert_invalid(report, host, relative)
                        self.assertFalse(wrong_data.exists())
                    finally:
                        path.write_bytes(original)
            with self.subTest(host=host, restored=True):
                self.assert_healthy(self.installer(host, "--doctor-only"), host)

    def test_bad_staged_cursor_hook_preserves_working_installation(self) -> None:
        host = "cursor"
        dest = self.home / HOSTS[host][0]
        self.installer(host, "--install", "--doctor")
        source = shutil.copytree(dest, self.workspace / "damaged replacement")
        marker = dest / "existing installation"
        marker.write_text("keep", encoding="utf-8")
        hooks = ADAPTERS[host][1]
        registration = source / hooks
        registration.write_bytes(registration.read_bytes().replace(b"run-hook.sh", b"missing.sh", 1))
        report = self.installer(host, "--upgrade", "--doctor", source=source, expected=1)
        self.assert_invalid(report, host, hooks)
        self.assertNotEqual(Path(report["plugin_root"]).resolve(), dest)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep")
        self.assertEqual(list(dest.parent.iterdir()), [dest])
        self.assert_healthy(self.installer(host, "--doctor-only"), host)
