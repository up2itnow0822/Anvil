"""Cross-check the published MCP schemas and the CLI argument vectors (REQ-002)."""
from __future__ import annotations

import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any

from server.cli import _build_parser, _dispatch_args, _parse_args
from server.mcp_http import create_http_server
from server.mcp_server import HANDLERS
from server.tool_inputs import validate_inputs

ROOT = Path(__file__).resolve().parents[1]

ACTION_INPUTS = {
    "capture_cli": {"command": ["echo", "ready"]},
    "capture_http": {"url": "http://localhost"},
    "record_check": {"check_id": "one", "evidence_path": "uat/evidence/log.txt"},
    "record_fix": {"check_id": "one", "description": "Rebuilt"},
    "handoff_save": {"content": "Resume here"},
    "solution_add": {"title": "Decision", "body": "Build locally."},
    "feedback_add": {"title": "Improve help"},
    "record_receipt": {"stage": "plan"},
    "result_read": {"result_id": "0" * 32},
}


def cli_flags(fields: dict) -> list[str]:
    flags = []
    for key, value in fields.items():
        flags.append("--cmd-args" if key == "command" else "--" + key.replace("_", "-"))
        flags.extend(value if isinstance(value, list) else [value])
    return flags


class TestInputContract(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.data = self.root / "state"
        self.env = {"HOME": str(self.root), "PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"}
        self.parser = _build_parser()

    def _stdio(self, *requests: dict) -> list:
        frames = "".join(json.dumps(dict(req, id=i, jsonrpc="2.0")) + "\n" for i, req in enumerate(requests, 1))
        proc = subprocess.run(
            [sys.executable, "-m", "server.mcp_server", "--data-dir", str(self.data)],
            input=frames, cwd=ROOT, env=self.env, capture_output=True, text=True, check=True, timeout=15,
        )
        results = [json.loads(line) for line in proc.stdout.splitlines()]
        self.assertEqual([r["id"] for r in results], list(range(1, len(requests) + 1)), proc.stderr)
        return [r["result"] for r in results]

    def _cli(self, *tokens: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "server.cli", "--data-dir", str(self.data), "--cwd", str(self.root), *tokens],
            cwd=ROOT, env=self.env, capture_output=True, text=True, timeout=15,
        )

    def _parsed(self, *argv: str) -> dict:
        ns = _parse_args(self.parser, list(argv))
        name, inputs = _dispatch_args(ns)
        self.assertEqual(name, "anvil_" + ns.cmd)
        return validate_inputs(name, inputs)

    def _field_example(self, key: str, field: dict) -> tuple[list[str], Any]:
        aliases = {
            "command": "--cmd-args", "smoke_command": "--smoke-cmd", "version": "--set-version",
            "include_tier1": "--no-tier1", "require_clean_git": "--allow-dirty",
        }
        flag = aliases.get(key, "--" + key.replace("_", "-"))
        if field["type"] == "boolean":
            return [aliases.get(key, "--no-" + flag[2:])], False
        if field["type"] == "array":
            return [flag, "one", "two words"], ["one", "two words"]
        if field["type"] == "object":
            return [flag, '{"X-Name":"test"}'], {"X-Name": "test"}
        if field["type"] == "integer":
            return [flag, "42"], 42
        sample = {"method": "POST", "url": "http://localhost", "version": "1.2.3",
                  "result_id": "0" * 32}.get(key, "sample text")
        value = field.get("enum", [sample])[-1]
        return [flag, value], value

    def test_every_advertised_field_and_action_has_a_typed_cli_equivalent(self) -> None:
        tools = self._stdio({"method": "tools/list"})[0]["tools"]
        self.assertEqual(len(tools), 8)
        self.assertEqual({tool["name"] for tool in tools}, set(HANDLERS))
        for tool in tools:
            fields = tool["inputSchema"]["properties"]
            cmd = tool["name"].removeprefix("anvil_")
            actions = fields.get("action", {}).get("enum", [])
            for action in actions:
                with self.subTest(tool=cmd, action=action):
                    extras = cli_flags(ACTION_INPUTS.get(action, {}))
                    self.assertEqual(self._parsed(cmd, action, *extras)["action"], action)
            for key, field in fields.items():
                if key == "action":
                    continue
                with self.subTest(tool=cmd, field=key):
                    args, value = self._field_example(key, field)
                    expected = {"action": actions[0]} if actions else {}
                    result = self._parsed(cmd, *actions[:1], *args)
                    self.assertEqual(result, dict(expected, **{key: value}))
                    self.assertIs(type(result[key]), type(value))

    def test_common_flags_defaults_and_literal_list_entries(self) -> None:
        for argv in (["--cwd", "root", "--data-dir", "data", "map"], ["map", "--cwd", "root", "--data-dir", "data"]):
            ns = _parse_args(self.parser, argv)
            self.assertEqual(ns.data_dir, "data")
            self.assertEqual(_dispatch_args(ns), ("anvil_map", {"cwd": "root"}))
        self.assertEqual(self._parsed("market"), validate_inputs("anvil_market", {}))
        self.assertEqual(self._parsed("security"), {})
        values = self._parsed("state", "classify", "--files=-x", "--files=--help", "--files=--", "--task=--")
        self.assertEqual(values["files"], ["-x", "--help", "--"])
        self.assertEqual(values["task"], "--")
        check = self._parsed("uat", "record_check", "--outcome", " pass ", *cli_flags(ACTION_INPUTS["record_check"]))
        self.assertEqual(check["outcome"], "PASS")
        capture = self._parsed("uat", "capture_cli", "--cmd-args", "--", "echo", "", " ")
        self.assertEqual(capture["command"], ["echo", "", " "])

    def _invalid_actions(self, cmd, action, values):
        requests = []
        for missing in values:
            incomplete = {k: v for k, v in values.items() if k != missing}
            blank = {**values, missing: [" ", "echo"] if missing == "command" else "\u0085 \t"}
            for fields in (incomplete, blank):
                cli = self._cli(cmd, action, *cli_flags(fields))
                self.assertEqual(cli.returncode, 1, (action, fields))
                self.assertIn(missing, json.loads(cli.stdout)["error"])
                params = {"name": "anvil_" + cmd, "arguments": dict(fields, action=action, cwd=str(self.root))}
                requests.append({"method": "tools/call", "params": params})
        return requests

    def test_action_help_and_missing_inputs_before_writes(self) -> None:
        # REQ-020: the CLI guide and MCP reject incomplete actions before opening state.
        requests = []
        for tool in self._stdio({"method": "tools/list"})[0]["tools"]:
            actions = tool["inputSchema"]["properties"].get("action", {}).get("enum", [])
            cmd = tool["name"].removeprefix("anvil_")
            if cmd not in ("uat", "state"):
                continue
            help_lines = self._cli(cmd, "--help").stdout.splitlines()
            for action in set(actions).intersection(ACTION_INPUTS):
                values = ACTION_INPUTS[action]
                flags = [flag for flag in cli_flags(values) if flag.startswith("--")]
                self.assertTrue(any(action in line and all(f in line for f in flags) for line in help_lines), action)
                requests.extend(self._invalid_actions(cmd, action, values))
        self.assertEqual(len(requests), 24)
        for result in self._stdio(*requests):
            self.assertTrue(result["isError"], result)
            self.assertEqual(result["structuredContent"]["status"], "error")
        self.assertFalse((self.data / "state.sqlite").exists())
        self.assertFalse((self.root / "uat").exists())
        self.assertFalse((self.root / "docs").exists())

    def test_smoke_command_owns_flags_including_child_separator(self) -> None:
        child = [sys.executable, "-c", "import sys,json; print(json.dumps(sys.argv[1:]))",
                 "--help", "--", "--cwd", "other folder", "--timeout", "2"]
        cli = self._cli("ship", "clean_room_smoke", "--timeout", "10", "--smoke-cmd", "--", *child)
        self.assertEqual(cli.returncode, 0, cli.stderr + cli.stdout)
        request = {"method": "tools/call", "params": {"name": "anvil_ship", "arguments": {
            "action": "clean_room_smoke", "cwd": str(self.root), "timeout": 10, "smoke_command": child,
        }}}
        for response in (json.loads(cli.stdout), self._stdio(request)[0]["structuredContent"]):
            self.assertEqual(response["status"], "pass", response)
            self.assertEqual(response["command"], child)
            self.assertEqual(json.loads(response["stdout_tail"]), child[3:])

    def test_invalid_arguments_are_structured_and_do_not_reach_engines(self) -> None:
        cases = [
            ("map", []), ("map", None), ("quality", {"scope": "unknown"}),
            ("security", {"include_tier1": "false"}), ("state", {"action": "classify", "estimated_loc": True}),
            ("state", {"action": "record_receipt", "paylod": {}}), ("state", {"action": "solution_search", "limit": -1}),
            ("uat", {"action": "init", "journeys": ["one", False]}), ("uat", {}),
            ("uat", {"action": "init", "cwd": str(self.root), "headers": {"X-Test": False}}),
            ("uat", {"action": "capture_http", "headers": {"x": 1}, "url": "http://localhost"}),
            ("ship", {"action": "clean_room_smoke", "timeout": 0}), ("ship", {"action": "clean_room_smoke", "smoke_command": []}),
            ("ship", {"action": "review_scope", "cwd": str(self.root), "export_source": True}),
            ("ship", {"action": "preflight", "export_source": True}),
            ("market", {"data_dir": "other"}), ("doctor", {"cwd": 123}),
        ]
        requests = [{"method": "tools/call", "params": {"name": "anvil_" + cmd, "arguments": args}} for cmd, args in cases]
        for case, result in zip(cases, self._stdio(*requests)):
            with self.subTest(case=case):
                self.assertTrue(result["isError"], result)
                self.assertEqual(result["structuredContent"]["status"], "error")
        self.assertFalse((self.data / "state.sqlite").exists())
        for argv in (("state", "record_receipt", "--payload", "{"), ("state", "classify", "--estimated-loc", "-1"),
                     ("uat", "capture_http", "--url", "http://localhost:invalid"),
                     ("uat", "capture_http", "--url", "http://localhost", "--headers", '{"x":1}')):
            result = self._cli(*argv)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.root / "uat").exists())
        self.assertFalse((self.data / "state.sqlite").exists())

    def test_database_error_reaches_all_clients_and_preserves_the_profile(self) -> None:
        self.data.mkdir()
        db = self.data / "state.sqlite"
        original = b"not an SQLite file"
        db.write_bytes(original)
        cli = self._cli("state", "status")
        self.assertEqual(cli.returncode, 1)
        self.assertNotIn("Traceback", cli.stderr)
        response = json.loads(cli.stdout)
        self.assertEqual(response["status"], "error")
        self.assertIn("not a database", response["error"])
        call = {"method": "tools/call", "params": {"name": "anvil_state", "arguments": {
            "action": "status", "cwd": str(self.root),
        }}}
        stdio = self._stdio(call)[0]
        self.assertTrue(stdio["isError"])
        self.assertEqual(stdio["structuredContent"], response)
        server = create_http_server(port=0, data_dir=str(self.data), auth_token="local-test")
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        self.addCleanup(conn.close)
        body = json.dumps(dict(call, jsonrpc="2.0", id=1))
        conn.request("POST", "/mcp", body=body, headers={"Authorization": "Bearer local-test"})
        reply = conn.getresponse()
        self.assertEqual(reply.status, 200)
        self.assertEqual(json.loads(reply.read())["result"], stdio)
        self.assertEqual(db.read_bytes(), original)

    def test_http_bridge_validates_the_same_arguments_as_stdio(self) -> None:
        server = create_http_server(port=0, data_dir=str(self.data), auth_token="local-test")
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
        self.addCleanup(conn.close)
        for estimate, invalid in ((350, False), (350.0, False), (350.5, True), ("350", True), (False, True)):
            args = {"action": "classify", "cwd": str(self.root), "estimated_loc": estimate, "files": []}
            call = {"method": "tools/call", "params": {"name": "anvil_state", "arguments": args}}
            body = json.dumps(dict(call, jsonrpc="2.0", id=1))
            conn.request("POST", "/mcp", body=body, headers={"Authorization": "Bearer local-test"})
            reply = conn.getresponse()
            self.assertEqual(reply.status, 200)
            result = json.loads(reply.read())["result"]
            self.assertEqual(result, self._stdio(call)[0])
            self.assertIs(result["isError"], invalid)
            if not invalid:
                self.assertEqual(result["structuredContent"]["track"], "Full")
