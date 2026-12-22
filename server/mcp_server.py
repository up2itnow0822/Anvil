"""Strict NDJSON JSON-RPC 2.0 stdio MCP server exposing Anvil's 8 coarse-grained engineering tools."""
from __future__ import annotations

import argparse
import json
import signal
import sqlite3
import sys
from http.client import HTTPMessage
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from . import VERSION
from .common import cap_payload, resolve_data_dir
from .engines.doctor import run_doctor
from .engines.market_audit import run_market_audit
from .engines.quality import run_quality_check
from .engines.repo_map import run_repo_map
from .engines.security import run_security_scan
from .engines.ship_engine import run_ship_tool
from .engines.uat_ledger import run_uat_tool
from .mcp_protocol import (
    CACHE_FIELDS,
    CAPABILITIES,
    HEADER_MISMATCH,
    INSTRUCTIONS,
    LEGACY_PROTOCOLS,
    MODERN_PROTOCOL,
    SERVER_INFO,
    SUPPORTED_PROTOCOLS,
    VERSION_KEY,
    modern_header_mismatch,
    modern_metadata_error,
    modern_request,
    read_http_version,
    result_frame,
    rpc_error,
    unsupported_version,
    valid_id,
)
from .state_db import run_state_tool
from .tool_inputs import TOOL_SPECS, validate_inputs

HANDLERS = {
    "anvil_map": run_repo_map,
    "anvil_quality": run_quality_check,
    "anvil_security": run_security_scan,
    "anvil_uat": run_uat_tool,
    "anvil_ship": run_ship_tool,
    "anvil_market": run_market_audit,
    "anvil_state": run_state_tool,
    "anvil_doctor": run_doctor,
}


def dispatch_tool(name: str, args: Dict[str, Any], data_dir: Path) -> Dict[str, Any]:
    if name not in HANDLERS:
        raise KeyError(f"Unknown tool: {name}")
    try:
        inputs = validate_inputs(name, args)
        if name != "anvil_map":
            inputs["data_dir"] = data_dir
        return cap_payload(HANDLERS[name](**inputs), data_dir=data_dir, label=name)
    except sqlite3.Error as exc:
        return {"status": "error", "error": f"Anvil could not access SQLite state ({exc}). Check the profile with anvil doctor."}
    except (ValueError, OSError, OverflowError) as exc:
        return {"status": "error", "error": str(exc)}


def _send(proto_out: Any, obj: Dict[str, Any]) -> None:
    line = json.dumps(obj, separators=(",", ":"), default=str) + "\n"
    proto_out.write(line.encode("utf-8"))
    proto_out.flush()


def _call_tool(req_id: Any, params: dict, data_dir: Path, modern: bool) -> Dict[str, Any]:
    name = params.get("name", "")
    arguments = params.get("arguments", {})
    if modern and (not isinstance(name, str) or not name or not isinstance(arguments, dict)):
        return rpc_error(req_id, -32602, "Tool call requires a name and an optional arguments object")
    name = str(name)
    if name not in HANDLERS:
        return rpc_error(req_id, -32602, f"Unknown tool: {name}")
    if modern and ("inputResponses" in params or "requestState" in params):
        return rpc_error(req_id, -32602, "This server has no pending input request")

    try:
        result = dispatch_tool(name, arguments, data_dir)
    except Exception as exc:
        if modern:
            return rpc_error(req_id, -32603, "Internal tool error")
        if isinstance(exc, KeyError):
            return rpc_error(req_id, -32602, str(exc))
        return result_frame(req_id, {
            "content": [{"type": "text", "text": f"Tool `{name}` error: {exc}"}],
            "isError": True,
        })
    return result_frame(req_id, {
        "content": [{"type": "text", "text": json.dumps(result, indent=2, default=str)}],
        "structuredContent": result,
        "isError": result.get("status") == "error",
    }, modern=modern)


def _list_tools(req_id: Any, params: dict, modern: bool) -> Dict[str, Any]:
    if modern and "cursor" in params:
        return rpc_error(req_id, -32602, "Invalid tools/list cursor")
    payload: Dict[str, Any] = {"tools": TOOL_SPECS}
    if modern:
        payload.update(CACHE_FIELDS)
    return result_frame(req_id, payload, modern=modern)


def _dispatch_rpc(
    method: str, req_id: Any, params: dict, data_dir: Path, modern: bool,
) -> Tuple[int, dict]:
    if method == "tools/call":
        return 200, _call_tool(req_id, params, data_dir, modern)
    if method == "tools/list":
        return 200, _list_tools(req_id, params, modern)
    if modern:
        if method == "server/discover":
            return 200, result_frame(req_id, {
                "supportedVersions": SUPPORTED_PROTOCOLS,
                "capabilities": CAPABILITIES,
                "instructions": INSTRUCTIONS,
                **CACHE_FIELDS,
            }, modern=True)
    elif method == "initialize":
        requested = params.get("protocolVersion")
        chosen = requested if requested in LEGACY_PROTOCOLS else LEGACY_PROTOCOLS[1]
        return 200, result_frame(req_id, {
            "protocolVersion": chosen,
            "capabilities": CAPABILITIES,
            "serverInfo": SERVER_INFO,
            "instructions": INSTRUCTIONS,
        })
    elif method == "ping":
        return 200, result_frame(req_id, {})
    return (404 if modern else 200), rpc_error(req_id, -32601, f"Method not found: {method}")


def _modern_error(
    req_id: Any, method: str, params: dict, headers: Optional[HTTPMessage],
) -> Optional[dict]:
    metadata = params.get("_meta")
    invalid = modern_metadata_error(metadata)
    if invalid is not None:
        return rpc_error(req_id, -32602, invalid)
    version = metadata[VERSION_KEY]
    if headers is not None:
        mismatch = modern_header_mismatch(headers, version, method, params)
        if mismatch is not None:
            return rpc_error(req_id, HEADER_MISMATCH, f"Missing or mismatched {mismatch} header")
    if version in LEGACY_PROTOCOLS:
        return rpc_error(req_id, -32602, "Use initialize for legacy protocol versions")
    if version != MODERN_PROTOCOL:
        return unsupported_version(req_id, version)
    return None


def _valid_envelope(req: dict) -> bool:
    return (
        req.get("jsonrpc") == "2.0"
        and isinstance(req.get("method"), str)
        and ("id" not in req or valid_id(req["id"]))
    )


def _handle_request(
    req: Dict[str, Any], data_dir: Path, headers: Optional[HTTPMessage] = None,
) -> Tuple[int, Optional[dict]]:
    method = req.get("method")
    req_id = req.get("id")
    if not _valid_envelope(req):
        return 400, rpc_error(None, -32600, "Invalid Request")

    version_header, error = read_http_version(headers, req_id) if headers is not None else (None, None)
    if error is not None:
        return 400, error
    header_unsupported = version_header is not None and version_header not in SUPPORTED_PROTOCOLS

    # No notification dispatches an engine or receives a JSON-RPC response.
    if "id" not in req:
        return (400 if header_unsupported else 202), None

    raw_params = req.get("params")
    params = raw_params if isinstance(raw_params, dict) else {}
    modern = modern_request(method, params, req.get("_meta"), version_header, headers)
    error = _modern_error(req_id, method, params, headers) if modern else None
    if error is not None:
        return 400, error
    if header_unsupported:
        return 400, unsupported_version(req_id, version_header)
    return _dispatch_rpc(method, req_id, params, data_dir, modern)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Anvil NDJSON stdio MCP server")
    parser.add_argument("--data-dir", default=None)
    parser.add_argument("--version", action="store_true")
    ns = parser.parse_args(argv)
    if ns.version:
        sys.stdout.write(f"anvil-mcp {VERSION}\n")
        return 0

    data_dir = resolve_data_dir(ns.data_dir)
    # Protocol hygiene: reserve raw stdout strictly for NDJSON JSON-RPC frames
    proto_out = sys.stdout.buffer
    sys.stdout = sys.stderr

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    for raw_line in sys.stdin.buffer:
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except (ValueError, RecursionError):
            _send(proto_out, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if not isinstance(req, dict):
            _send(proto_out, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}})
            continue
        _, resp = _handle_request(req, data_dir)
        if resp is not None:
            _send(proto_out, resp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
