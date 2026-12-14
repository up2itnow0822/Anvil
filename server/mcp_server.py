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

SUPPORTED_PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")

TOOL_SPECS: List[Dict[str, Any]] = [
    {
        "name": "anvil_map",
        "description": "Generate a PageRank-ordered ~1K-token structural repo-map, import hubs, and active DOX AGENTS.md chain.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {"type": "string", "description": "Repository or directory path."},
                "max_files": {"type": "integer", "description": "Maximum ranked files to return (default 30)."},
                "focus": {"type": "string", "description": "Optional path substring filter."},
            },
        },
    },
    {
        "name": "anvil_quality",
        "description": "Run Boy-Scout diff-ratcheted (or full) code quality gate: LOC, complexity, nesting, params, clones, import cycles, net-new mocks, DOX drift, plus Tier 1 linters.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {"type": "string", "description": "Repository path."},
                "scope": {"type": "string", "enum": ["diff", "full"], "description": "Diff-ratcheted (default) or full scan."},
                "base_ref": {"type": "string", "description": "Optional git base ref for diff comparison."},
            },
        },
    },
    {
        "name": "anvil_security",
        "description": "Run OWASP 2025/ASVS/Agentic static security scan: AST sinks, prefix+entropy secrets, dependency/slopsquatting, MCP/skill poisoning, plus Tier 1 scanners.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {"type": "string", "description": "Repository path."},
                "include_tier1": {"type": "boolean", "description": "Auto-merge installed Tier 1 CLIs like bandit/shellcheck (default true)."},
            },
        },
    },
    {
        "name": "anvil_uat",
        "description": "Mechanically evidence-enforced black-box UAT ledger: init, capture_cli, capture_http, record_check, record_fix, verify_ears, finalize, status.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["init", "capture_cli", "capture_http", "record_check", "record_fix", "verify_ears", "finalize", "status"]},
                "cwd": {"type": "string"},
                "title": {"type": "string"},
                "journeys": {"type": "array", "items": {"type": "string"}},
                "name": {"type": "string"},
                "command": {"type": "array", "items": {"type": "string"}},
                "url": {"type": "string"},
                "method": {"type": "string"},
                "body": {"type": "string"},
                "check_id": {"type": "string"},
                "journey": {"type": "string"},
                "outcome": {"type": "string", "enum": ["PASS", "FAIL", "BLOCKED"]},
                "evidence_path": {"type": "string"},
                "summary": {"type": "string"},
                "req_ids": {"type": "array", "items": {"type": "string"}},
                "description": {"type": "string"},
                "spec_path": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "anvil_ship",
        "description": "Release engineering tool: preflight (HEAD-pinned receipts check), version_sync, changelog synthesis, clean_room_smoke (ephemeral isolated install+doctor).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["preflight", "version_sync", "changelog", "clean_room_smoke"]},
                "cwd": {"type": "string"},
                "version": {"type": "string", "description": "Set and verify static SemVer declarations with version_sync. Omit for a read-only check."},
                "since": {"type": "string"},
                "smoke_command": {"type": "array", "items": {"type": "string"}},
                "require_clean_git": {"type": "boolean"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "anvil_market",
        "description": "Code-truth GTM/marketing verifier: audits README, .agents/product-marketing.md, llms.txt, CLI flags, version claims, links, SEO/AEO/GEO, analytics instrumentation; or initializes spine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["audit", "init"]},
                "cwd": {"type": "string"},
                "product_name": {"type": "string"},
            },
        },
    },
    {
        "name": "anvil_state",
        "description": "Adaptive Tiny/Standard/Full classifier, HEAD-pinned receipts, secret-scrubbed context-relay handoffs, FTS5 docs/solutions memory, and Stage 6/7 feedback queue.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["classify", "status", "record_receipt", "handoff_save", "handoff_load", "solution_add", "solution_search", "feedback_add", "feedback_list"]},
                "cwd": {"type": "string"},
                "task": {"type": "string"},
                "files": {"type": "array", "items": {"type": "string"}},
                "estimated_loc": {"type": "integer"},
                "stage": {"type": "string"},
                "status": {"type": "string"},
                "summary": {"type": "string"},
                "payload": {"type": "object"},
                "conversation_id": {"type": "string"},
                "content": {"type": "string"},
                "consume": {"type": "boolean"},
                "title": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "body": {"type": "string"},
                "query": {"type": "string"},
                "source_stage": {"type": "string"},
                "severity": {"type": "string"},
                "evidence": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "anvil_doctor",
        "description": "Verify plugin invariants, agy plugin validate, env -i minimal-PATH probe, live MCP NDJSON handshake, synthetic hook protojson contracts, Tier 1 CLI matrix, and skill collisions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "cwd": {"type": "string"},
            },
        },
    },
]


def dispatch_tool(name: str, args: Dict[str, Any], data_dir: Path) -> Dict[str, Any]:
    handlers = {
        "anvil_map": lambda: run_repo_map(cwd=args.get("cwd"), max_files=int(args.get("max_files", 30)), focus=args.get("focus")),
        "anvil_quality": lambda: run_quality_check(cwd=args.get("cwd"), scope=str(args.get("scope", "diff")), base_ref=args.get("base_ref"), data_dir=data_dir),
        "anvil_security": lambda: run_security_scan(cwd=args.get("cwd"), include_tier1=bool(args.get("include_tier1", True)), data_dir=data_dir),
        "anvil_uat": lambda: run_uat_tool(action=str(args.get("action", "status")), cwd=args.get("cwd"), data_dir=data_dir, **{k: v for k, v in args.items() if k not in ("action", "cwd")}),
        "anvil_ship": lambda: run_ship_tool(action=str(args.get("action", "preflight")), cwd=args.get("cwd"), data_dir=data_dir, **{k: v for k, v in args.items() if k not in ("action", "cwd")}),
        "anvil_market": lambda: run_market_audit(action=str(args.get("action", "audit")), cwd=args.get("cwd"), data_dir=data_dir, product_name=args.get("product_name")),
        "anvil_state": lambda: run_state_tool(action=str(args.get("action", "status")), cwd=args.get("cwd"), data_dir=data_dir, **{k: v for k, v in args.items() if k not in ("action", "cwd")}),
        "anvil_doctor": lambda: run_doctor(cwd=args.get("cwd"), data_dir=data_dir),
    }
    fn = handlers.get(name)
    if fn is None:
        raise KeyError(f"Unknown tool: {name}")
    return cap_payload(fn(), data_dir=data_dir, label=name)


def _send(proto_out: Any, obj: Dict[str, Any]) -> None:
    line = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, default=str) + "\n"
    proto_out.write(line.encode("utf-8"))
    proto_out.flush()


def _handle_request(req: Dict[str, Any], data_dir: Path) -> Optional[Dict[str, Any]]:
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") if isinstance(req.get("params"), dict) else {}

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
        targs = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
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
        except ValueError:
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
