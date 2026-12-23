"""REQ-019 exercises MCP versions using subprocesses and real loopback HTTP."""
from __future__ import annotations

import base64
import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from server import VERSION
from server.mcp_http import create_http_server

ROOT = Path(__file__).resolve().parents[1]
CURRENT = "2026-07-28"
LEGACY = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
VERSION_KEY = "io.modelcontextprotocol/protocolVersion"
CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
CLIENT_KEY = "io.modelcontextprotocol/clientInfo"
SERVER_KEY = "io.modelcontextprotocol/serverInfo"
TOKEN = "disposable-mcp-version-test-token"


def request(method: str, req_id: int = 1, **params: object) -> dict:
    return {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}


def modern(method: str, req_id: int = 1, **params: object) -> dict:
    return request(method, req_id, _meta={VERSION_KEY: CURRENT, CAPABILITIES_KEY: {}}, **params)


def mirrored(body: dict) -> dict[str, str]:
    version = body["params"]["_meta"].get(VERSION_KEY, CURRENT)
    headers = {"MCP-Protocol-Version": version, "Mcp-Method": body["method"]}
    if body["method"] == "tools/call" and isinstance(body["params"].get("name"), str):
        headers["Mcp-Name"] = body["params"]["name"]
    return headers


class TestMCPVersions(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.project = self.root / "project"
        self.project.mkdir()
        home = self.root / "home"
        home.mkdir()
        self.data = self.root / "data"
        self.env = dict(os.environ, HOME=str(home), USERPROFILE=str(home))
        subprocess.run(["git", "init", "-q", str(self.project)], env=self.env, check=True, timeout=10)
        self.server = create_http_server(port=0, data_dir=str(self.data), auth_token=TOKEN)
        self.addCleanup(self.server.server_close)
        runner = threading.Thread(target=self.server.serve_forever, daemon=True)
        runner.start()
        self.addCleanup(runner.join, 5)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(self.conn.close)

    def stdio(self, *bodies: dict) -> list:
        frames = "".join(json.dumps(body) + "\n" for body in bodies)
        proc = subprocess.run(
            [sys.executable, "-B", "-m", "server.mcp_server", "--data-dir", str(self.data)],
            input=frames, cwd=ROOT, env=self.env, capture_output=True, text=True, check=True, timeout=15,
        )
        return [json.loads(line) for line in proc.stdout.splitlines()]

    def http(
        self, body: dict | None = None, *, verb: str = "POST", endpoint: str = "/mcp",
        headers: dict[str, str] | None = None, auth: bool = True,
    ) -> tuple[int, dict[str, str], dict | None]:
        fields = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
            **(headers or {}),
        }
        if auth:
            fields["Authorization"] = f"Bearer {TOKEN}"
        self.conn.request(verb, endpoint, body=None if body is None else json.dumps(body), headers=fields)
        response = self.conn.getresponse()
        raw = response.read()
        frame = json.loads(raw) if raw else None
        if raw and not isinstance(frame, dict):
            self.fail(f"Expected a JSON object in the HTTP {response.status} response")
        return response.status, dict(response.getheaders()), frame

    def rpc(self, body: dict, *, headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], dict]:
        code, fields, frame = self.http(body, headers=headers)
        if frame is None:
            self.fail(f"Expected a JSON-RPC frame in the HTTP {code} response")
        return code, fields, frame

    def assert_complete(self, frame: dict) -> dict:
        result = frame["result"]
        self.assertEqual(result["resultType"], "complete")
        self.assertEqual(result["_meta"][SERVER_KEY], {"name": "anvil-core", "version": VERSION})
        return result

    def test_legacy_does_not_open_get_stream_and_keeps_auth_and_routes(self) -> None:
        code, headers, _ = self.http(verb="GET", endpoint="/mcp?ignored=1")
        self.assertEqual(code, 405)
        self.assertEqual({name.strip() for name in headers["Allow"].split(",")}, {"POST", "DELETE"})
        self.assertEqual(self.http(verb="GET", auth=False)[0], 401)
        self.assertEqual(self.http(verb="GET", endpoint="/other")[0], 404)
        self.assertEqual(self.http(verb="GET", endpoint="/healthz", auth=False)[0], 200)
        self.assertEqual(self.http(verb="DELETE")[0], 204)
        code, headers, _ = self.http(verb="DELETE", headers={"MCP-Protocol-Version": CURRENT})
        self.assertEqual((code, headers["Allow"]), (405, "POST"))
        for proposal in (*LEGACY, CURRENT):
            init = request("initialize", protocolVersion=proposal)
            code, headers, frame = self.rpc(init)
            self.assertEqual(code, 200)
            expected = proposal if proposal in LEGACY else "2025-06-18"
            self.assertEqual(frame["result"]["protocolVersion"], expected)
            self.assertNotIn("Mcp-Session-Id", headers)
        code, _, frame = self.rpc(request("tools/list"), headers={"MCP-Protocol-Version": LEGACY[0]})
        self.assertEqual(code, 200)
        self.assertEqual(len(frame["result"]["tools"]), 8)
        self.assertNotIn("resultType", frame["result"])

    def test_stdio_discovery_direct_calls_and_interleaved_legacy(self) -> None:
        call = modern("tools/call", 1, name="anvil_state", arguments={"action": "status", "cwd": str(self.project)})
        discover = modern("server/discover", 2)
        legacy_init = request("initialize", 3, protocolVersion=LEGACY[0])
        legacy_progress = request("tools/list", 4, _meta={"progressToken": "legacy"})
        listed = modern("tools/list", 5)
        removed_ping = modern("ping", 6)
        legacy_ping = request("ping", 7)
        frames = self.stdio(call, discover, legacy_init, legacy_progress, listed, removed_ping, legacy_ping)
        self.assertEqual([frame["id"] for frame in frames], list(range(1, 8)))
        self.assertEqual(self.assert_complete(frames[0])["structuredContent"]["status"], "ok")
        result = self.assert_complete(frames[1])
        self.assertEqual(result["supportedVersions"], [CURRENT, *LEGACY])
        self.assertEqual(result["capabilities"], {"tools": {"listChanged": False}})
        for cacheable in (result, self.assert_complete(frames[4])):
            self.assertGreaterEqual(cacheable["ttlMs"], 0)
            self.assertIn(cacheable["cacheScope"], {"private", "public"})
        self.assertEqual(frames[2]["result"]["protocolVersion"], LEGACY[0])
        self.assertNotIn("resultType", frames[3]["result"])
        self.assertEqual(frames[3]["result"]["tools"], frames[4]["result"]["tools"])
        self.assertEqual(len(frames[4]["result"]["tools"]), 8)
        self.assertEqual(frames[5]["error"]["code"], -32601)
        self.assertEqual(frames[6]["result"], {})

    def test_http_direct_tool_and_interleaved_legacy(self) -> None:
        body = modern("tools/call", name="anvil_state", arguments={"action": "status", "cwd": str(self.project)})
        modern_headers = {key.lower(): value for key, value in mirrored(body).items()}
        code, fields, frame = self.rpc(body, headers=modern_headers)
        self.assertEqual(code, 200)
        self.assertEqual(fields["Content-Type"], "application/json")
        self.assertEqual(self.assert_complete(frame)["structuredContent"]["repo_root"], str(self.project.resolve()))
        initialization = request("initialize", 2, protocolVersion=LEGACY[0])
        self.assertEqual(self.rpc(initialization)[2]["result"]["protocolVersion"], LEGACY[0])
        discover = modern("server/discover", 3)
        code, _, frame = self.rpc(discover, headers=mirrored(discover))
        self.assertEqual(code, 200)
        self.assertEqual(self.assert_complete(frame)["supportedVersions"], [CURRENT, *LEGACY])
        self.assertEqual(self.rpc(request("ping", 4))[2]["result"], {})
        self.assertEqual(self.http(body, headers=modern_headers, auth=False)[0], 401)

    def test_invalid_metadata_and_mirrored_headers_have_no_side_effects(self) -> None:
        def write_request() -> dict:
            return modern("tools/call", name="anvil_state", arguments={
                "action": "record_receipt", "stage": "plan", "cwd": str(self.project),
            })

        cases = (
            ("MCP-Protocol-Version", None, -32020), ("Mcp-Method", None, -32020),
            ("Mcp-Name", None, -32020), ("Mcp-Name", "anvil_uat", -32020),
            ("Mcp-Method", "tools/list", -32020), ("MCP-Protocol-Version", LEGACY[0], -32020),
            ("Mcp-Name", "=?base64?!?=", -32020),
        )
        for header, value, expected in cases:
            with self.subTest(header=header, value=value):
                body = write_request()
                headers = mirrored(body)
                if value is None:
                    headers.pop(header)
                else:
                    headers[header] = value
                code, _, frame = self.rpc(body, headers=headers)
                self.assertEqual((code, frame["id"], frame["error"]["code"]), (400, 1, expected))
        for meta in ({VERSION_KEY: CURRENT}, {VERSION_KEY: CURRENT, CAPABILITIES_KEY: []},
                     {CAPABILITIES_KEY: {}}, {VERSION_KEY: CURRENT, CAPABILITIES_KEY: {}, CLIENT_KEY: {"name": "client"}}):
            with self.subTest(meta=meta):
                body = write_request()
                body["params"]["_meta"] = meta
                code, _, frame = self.rpc(body, headers=mirrored(body))
                self.assertEqual((code, frame["error"]["code"]), (400, -32602))
                self.assertEqual(self.stdio(body)[0]["error"]["code"], -32602)
        unversioned = write_request()
        standard_fields = mirrored(unversioned)
        del standard_fields["MCP-Protocol-Version"]
        del unversioned["params"]["_meta"]
        code, _, frame = self.rpc(unversioned, headers=standard_fields)
        self.assertEqual((code, frame["error"]["code"]), (400, -32602))
        for unsupported in ("1900-01-01", ""):
            code, _, frame = self.rpc(unversioned, headers={"MCP-Protocol-Version": unsupported})
            self.assertEqual((code, frame["error"]["code"]), (400, -32022))
            self.assertEqual(frame["error"]["data"]["requested"], unsupported)
        self.assertEqual(list(self.data.iterdir()), [])
        body = write_request()
        headers = mirrored(body)
        encoded = base64.b64encode(b"anvil_state").decode("ascii")
        headers["Mcp-Name"] = f"=?base64?{encoded}?="
        self.assertFalse(self.rpc(body, headers=headers)[2]["result"]["isError"])
        self.assertTrue(list(self.data.iterdir()))

    def test_modern_protocol_and_tool_error_shapes(self) -> None:
        unknown = modern("resources/read", 1, uri="temporary-resource")
        unsupported = modern("server/discover", 2)
        unsupported["params"]["_meta"][VERSION_KEY] = "1900-01-01"
        missing_tool = modern("tools/call", 3, name="temporary_unknown_tool")
        invalid = modern("tools/call", 4, name="anvil_state", arguments=["status"])
        tool_error = modern("tools/call", 5, name="anvil_state", arguments={"action": "invalid"})
        bodies = (unknown, unsupported, missing_tool, invalid, tool_error)
        stdio = self.stdio(*bodies)
        codes = [404, 400, 200, 200, 200]
        for body, frame_stdio, expected_status in zip(bodies, stdio, codes):
            headers = mirrored(body)
            if body is unknown:
                headers["Mcp-Name"] = body["params"]["uri"]
            code, _, frame = self.rpc(body, headers=headers)
            self.assertEqual(code, expected_status, frame)
            self.assertEqual(frame, frame_stdio)
        self.assertEqual([frame["error"]["code"] for frame in stdio[:4]], [-32601, -32022, -32602, -32602])
        self.assertEqual(stdio[1]["error"]["data"], {"supported": [CURRENT, *LEGACY], "requested": "1900-01-01"})
        self.assertTrue(self.assert_complete(stdio[4])["isError"])
        self.assertEqual(list(self.data.iterdir()), [])

    def test_invalid_envelopes_return_the_same_error_on_both_transports(self) -> None:
        legacy = request("tools/list")
        invalid = (dict(legacy, method=None), dict(legacy, id=True), dict(legacy, jsonrpc="1.0"))
        expected = {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Invalid Request"}}
        self.assertEqual(self.stdio(*invalid, legacy), [expected] * len(invalid) + [self.rpc(legacy)[2]])
        for body in invalid:
            with self.subTest(body=body):
                code, _, frame = self.rpc(body)
                self.assertEqual((code, frame), (400, expected))

    def test_origin_validation_and_notification_silence(self) -> None:
        notify = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        self.assertEqual(self.http(notify)[::2], (202, None))
        self.assertEqual(self.http(notify, headers={"MCP-Protocol-Version": ""})[::2], (400, None))
        cancelled = {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 5}}
        self.assertEqual(len(self.stdio(notify, cancelled, modern("tools/list"))), 1)
        same_origin = f"http://localhost:{self.port}"
        self.assertEqual(self.http(verb="GET", headers={"Origin": same_origin})[0], 405)
        self.assertEqual(self.http(verb="GET", headers={"Origin": f"http://127.0.0.1:{self.port}"})[0], 405)
        for origin in ("http://unrelated.example", "null", f"http://localhost:{self.port}/path"):
            with self.subTest(origin=origin):
                headers = {"Origin": origin}
                self.assertEqual(self.http(modern("tools/list"), headers=headers)[0], 403)
                self.assertEqual(self.http(verb="GET", headers=headers)[0], 403)
                self.assertEqual(self.http(verb="DELETE", headers=headers)[0], 403)
