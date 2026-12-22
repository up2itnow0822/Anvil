"""Zero-dependency Streamable HTTP MCP bridge for remote connectors (ChatGPT & Claude web)."""
from __future__ import annotations

import argparse
import hmac
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import VERSION
from .common import resolve_data_dir
from .mcp_server import _handle_request

MAX_BODY_BYTES = 2 * 1024 * 1024


class _AnvilHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, addr: Tuple[str, int], data_dir: Path, auth_token: str) -> None:
        self.data_dir = data_dir
        self.auth_token = auth_token
        super().__init__(addr, _MCPRequestHandler)


class _MCPRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        sys.stderr.write(f"[anvil-mcp-http] {self.address_string()} - {format % args}\n")

    def _send_json(self, code: int, payload: Optional[Dict[str, Any]], close: bool = False) -> None:
        body = b"" if payload is None else json.dumps(payload, separators=(",", ":"), default=str).encode("utf-8")
        if close or code >= 400:
            self.close_connection = True
        self.send_response(code)
        if body:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _authorized(self) -> bool:
        expected = getattr(self.server, "auth_token", "")
        if not expected:
            return True
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return False
        provided = header[7:].strip()
        return hmac.compare_digest(provided, expected)

    def _read_json_body(self) -> Tuple[int, Optional[Any]]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError:
            return 400, None
        if length < 0 or length > MAX_BODY_BYTES:
            return 413, None
        raw = self.rfile.read(length) if length else b""
        try:
            return 200, json.loads(raw.decode("utf-8"))
        except (ValueError, RecursionError):
            return 400, None

    def do_GET(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] == "/healthz":
            self._send_json(200, {"status": "ok", "server": "anvil-core", "version": VERSION, "transport": "streamable-http"})
            return
        self._send_json(404, {"error": "Not found"})

    def do_DELETE(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] != "/mcp":
            self._send_json(404, {"error": "Not found"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "Unauthorized"})
            return
        self._send_json(204, None)

    def do_POST(self) -> None:  # noqa: N802
        if self.path.split("?", 1)[0] != "/mcp":
            self._send_json(404, {"error": "Not found"})
            return
        if not self._authorized():
            self._send_json(401, {"error": "Unauthorized"})
            return
        code, req = self._read_json_body()
        if code != 200 or not isinstance(req, dict):
            err_code = -32700 if code == 400 else -32600
            self._send_json(code if code != 200 else 400, {"jsonrpc": "2.0", "id": None, "error": {"code": err_code, "message": "Invalid JSON-RPC request"}})
            return
        resp = _handle_request(req, getattr(self.server, "data_dir"))
        if resp is None:
            self._send_json(202, None)
            return
        self._send_json(200, resp)


def create_http_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    data_dir: Optional[str] = None,
    auth_token: Optional[str] = None,
) -> _AnvilHTTPServer:
    resolved_data = resolve_data_dir(data_dir)
    token = os.environ.get("ANVIL_MCP_TOKEN", "") if auth_token is None else auth_token
    return _AnvilHTTPServer((host, port), resolved_data, token)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Anvil Streamable HTTP MCP server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1 loopback)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default 8765)")
    parser.add_argument("--data-dir", default=None, help="Override persistent data directory")
    ns = parser.parse_args(argv)
    srv = create_http_server(host=ns.host, port=ns.port, data_dir=ns.data_dir)
    actual_host, actual_port = srv.server_address[:2]
    sys.stderr.write(f"Anvil Streamable HTTP MCP listening on http://{actual_host}:{actual_port}/mcp\n")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
