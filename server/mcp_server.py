"""Strict NDJSON JSON-RPC 2.0 stdio MCP server exposing Anvil's 8 coarse-grained engineering tools."""
from __future__ import annotations

import argparse
import json
import signal
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import VERSION
from .common import cap_payload, resolve_data_dir
from .engines.doctor import run_doctor
from .engines.market_audit import run_market_audit
from .engines.quality import run_quality_check
from .engines.repo_map import run_repo_map
from .engines.security import run_security_scan
from .engines.ship_engine import run_ship_tool
from .engines.uat_ledger import run_uat_tool
from .state_db import run_state_tool
from .tool_inputs import TOOL_SPECS, validate_inputs

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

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
    except (ValueError, OSError, OverflowError) as exc:
        return {"status": "error", "error": str(exc)}


def _send(proto_out: Any, obj: Dict[str, Any]) -> None:
    line = json.dumps(obj, separators=(",", ":"), default=str) + "\n"
    proto_out.write(line.encode("utf-8"))
    proto_out.flush()


def _handle_request(req: Dict[str, Any], data_dir: Path) -> Optional[Dict[str, Any]]:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params")
    if not isinstance(params, dict):
        params = {}

    # Notifications have no id and MUST NOT receive a response
    if req_id is None:
        return None

    if method == "initialize":
        client_ver = str(params.get("protocolVersion", ""))
        chosen = client_ver if client_ver in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[1]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": chosen,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "anvil-core", "version": VERSION},
                "instructions": "Anvil deterministic engineering toolbelt (8 tools: map, quality, security, uat, ship, market, state, doctor).",
            },
        }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOL_SPECS}}
    if method == "tools/call":
        tname = str(params.get("name", ""))
        targs = params.get("arguments", {})
        try:
            res = dispatch_tool(tname, targs, data_dir)
            is_err = res.get("status") == "error"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, indent=2, default=str)}],
                    "structuredContent": res,
                    "isError": is_err,
                },
            }
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32602, "message": str(exc)}}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"Tool `{tname}` error: {exc}"}],
                    "isError": True,
                },
            }
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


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
        resp = _handle_request(req, data_dir)
        if resp is not None:
            _send(proto_out, resp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
