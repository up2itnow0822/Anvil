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
        env = {
            "HOME": str(Path.home()),
            "PATH": "/usr/bin:/bin",
            "PLUGIN_ROOT": str(REPO_ROOT),
            "PLUGIN_DATA": str(data_dir),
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


if __name__ == "__main__":
    unittest.main()
