"""Zero-mock live subprocess NDJSON MCP protocol tests (REQ-002)."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestMCPProtocol(unittest.TestCase):
    def _run_mcp(self, messages: list, data_dir: Path) -> tuple:
        home = data_dir.parent / "home"
        home.mkdir(exist_ok=True)
        env = {
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "PLUGIN_ROOT": str(REPO_ROOT),
            "PLUGIN_DATA": str(data_dir),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        payload = "\n".join(json.dumps(m) for m in messages) + "\n"
        proc = subprocess.run(
            ["/bin/sh", str(REPO_ROOT / "scripts" / "run-mcp.sh"), "--data-dir", str(data_dir)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=15,
            env=env,
            check=False,
        )
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        parsed = [json.loads(ln) for ln in lines]
        return proc.returncode, parsed, proc.stderr

    def test_handshake_tools_call_and_clean_eof(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            data_dir = Path(td) / "data"
            msgs = [
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1.0"}},
                },
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {"name": "anvil_state", "arguments": {"action": "classify", "task": "Fix typo in 1 line", "cwd": str(REPO_ROOT)}},
                },
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {"name": "anvil_map", "arguments": {"cwd": str(REPO_ROOT), "max_files": 5}},
                },
            ]
            code, responses, _ = self._run_mcp(msgs, data_dir)
            self.assertEqual(code, 0)
            # Notification MUST NOT produce a response -> exactly 5 responses for 5 requests
            self.assertEqual(len(responses), 5)
            by_id = {r["id"]: r for r in responses}
            self.assertEqual(by_id[1]["result"]["protocolVersion"], "2025-06-18")
            tools = by_id[2]["result"]["tools"]
            self.assertEqual(len(tools), 8)
            self.assertEqual(by_id[3]["result"], {})
            classify_out = by_id[4]["result"]["structuredContent"]
            self.assertIn(classify_out["track"], ("Tiny", "Standard", "Full"))
            map_out = by_id[5]["result"]["structuredContent"]
            self.assertEqual(map_out["status"], "ok")
            self.assertGreater(map_out["total_source_files"], 5)

    def test_unknown_tool_returns_invalid_params(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            msgs = [
                {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "nonexistent_tool", "arguments": {}}},
            ]
            code, responses, _ = self._run_mcp(msgs, Path(td) / "data")
            self.assertEqual(code, 0)
            self.assertEqual(responses[0]["error"]["code"], -32602)

    def test_ship_version_sync_reports_drift_and_updates_json_and_toml(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            manifest = root / "plugin.json"
            manifest.write_text('{"name":"sample","version":"1.0.0"}\n', encoding="utf-8")
            project = root / "pyproject.toml"
            project.write_text('[project]\nname = "sample"\nversion = \'1.0.1\' # keep\n', encoding="utf-8")
            params = {"name": "anvil_ship", "arguments": {"action": "version_sync", "cwd": str(root)}}
            requests = []
            for request_id, opts in enumerate(({"version": "02.0.0"}, {}, {"version": "2.0.0"}, {}), start=1):
                requests.append({
                    "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
                    "params": dict(params, arguments=dict(params["arguments"], **opts)),
                })
            code, responses, stderr = self._run_mcp(requests, root / "data")
            self.assertEqual(code, 0, stderr)
            self.assertEqual([response["id"] for response in responses], [1, 2, 3, 4])
            invalid, drift, changed, verified = (response["result"] for response in responses)

            self.assertIs(invalid["isError"], True)
            self.assertIn("SemVer", invalid["structuredContent"]["error"])
            self.assertIs(drift["isError"], False)
            drift_details = drift["structuredContent"]
            self.assertEqual(drift_details["status"], "fail")
            self.assertIs(drift_details["in_sync"], False)
            self.assertEqual(drift_details["versions"], {"plugin.json": "1.0.0", "pyproject.toml": "1.0.1"})

            for response in (changed, verified):
                self.assertIs(response["isError"], False)
                result = response["structuredContent"]
                self.assertEqual(result["status"], "pass", result)
                self.assertIs(result["in_sync"], True)
                self.assertEqual(result["versions"], {"plugin.json": "2.0.0", "pyproject.toml": "2.0.0"})
            self.assertCountEqual(changed["structuredContent"]["updated"], ["plugin.json", "pyproject.toml"])
            self.assertEqual(json.loads(manifest.read_text(encoding="utf-8"))["version"], "2.0.0")
            self.assertIn("version = '2.0.0' # keep", project.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
