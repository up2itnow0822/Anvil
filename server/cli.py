"""Standalone CLI mirroring all 8 Anvil MCP tools plus hook dispatcher."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from . import VERSION
from .common import resolve_data_dir
from .hook_engine import run_hook_cli
from .mcp_http import main as run_mcp_http_cli
from .mcp_server import dispatch_tool


def _print_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2, default=str) + "\n")


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=argparse.SUPPRESS, help="Override persistent data directory")
    common.add_argument("--cwd", default=argparse.SUPPRESS, help="Target repository directory")

    parser = argparse.ArgumentParser(prog="anvil", description="Anvil deterministic engineering CLI", allow_abbrev=False)
    parser.add_argument("--version", action="store_true", help="Print version and exit")
    parser.add_argument("--data-dir", default=None, help="Override persistent data directory")
    parser.add_argument("--cwd", default=None, help="Target repository directory")

    sub = parser.add_subparsers(dest="cmd")

    p_map = sub.add_parser("map", parents=[common], allow_abbrev=False, help="Generate ranked structural repo-map and DOX chain")
    p_map.add_argument("--max-files", type=int, default=30)
    p_map.add_argument("--focus", default=None)

    p_qual = sub.add_parser("quality", parents=[common], allow_abbrev=False, help="Run diff-ratcheted or full code quality gate")
    p_qual.add_argument("--scope", choices=("diff", "full"), default="diff")
    p_qual.add_argument("--base-ref", default=None)

    p_sec = sub.add_parser("security", parents=[common], allow_abbrev=False, help="Run OWASP/ASVS/Agentic security scan")
    p_sec.add_argument("--no-tier1", action="store_true")

    p_uat = sub.add_parser("uat", parents=[common], allow_abbrev=False, help="Run mechanically evidence-enforced UAT ledger operations")
    p_uat.add_argument("action", choices=("init", "capture_cli", "capture_http", "record_check", "record_fix", "verify_ears", "finalize", "status"))
    p_uat.add_argument("--title", default="")
    p_uat.add_argument("--name", default="check")
    p_uat.add_argument("--url", default="")
    p_uat.add_argument("--method", default="GET")
    p_uat.add_argument("--check-id", default="")
    p_uat.add_argument("--journey", default="core")
    p_uat.add_argument("--outcome", default="FAIL")
    p_uat.add_argument("--evidence-path", default="")
    p_uat.add_argument("--summary", default="")
    p_uat.add_argument("--description", default="")
    p_uat.add_argument("--spec-path", default="SPEC.md")
    p_uat.add_argument("--cmd-args", nargs=argparse.REMAINDER, default=[])

    p_ship = sub.add_parser("ship", parents=[common], allow_abbrev=False, help="Run release preflight, version sync, changelog, or clean-room smoke")
    p_ship.add_argument("action", choices=("preflight", "version_sync", "changelog", "clean_room_smoke"))
    p_ship.add_argument("--set-version", default=None, help="Set and verify static release versions with version_sync")
    p_ship.add_argument("--since", default=None)
    p_ship.add_argument("--allow-dirty", action="store_true")
    p_ship.add_argument("--smoke-cmd", nargs=argparse.REMAINDER, default=None)

    p_mkt = sub.add_parser("market", parents=[common], help="Run code-truth GTM/marketing audit or initialize spine")
    p_mkt.add_argument("action", nargs="?", choices=("audit", "init"), default="audit")
    p_mkt.add_argument("--product-name", default=None)

    p_state = sub.add_parser("state", parents=[common], help="Adaptive sizing, receipts, handoffs, solutions, feedback queue")
    p_state.add_argument("action", choices=("classify", "status", "handoff_save", "handoff_load", "solution_add", "solution_search", "feedback_add", "feedback_list"))
    p_state.add_argument("--task", default="")
    p_state.add_argument("--title", default="")
    p_state.add_argument("--body", default="")
    p_state.add_argument("--query", default="")
    p_state.add_argument("--tags", nargs="*", default=[])
    p_state.add_argument("--content", default="")
    p_state.add_argument("--source-stage", default="maintain")
    p_state.add_argument("--severity", default="medium")
    p_state.add_argument("--evidence", default="")

    sub.add_parser("doctor", parents=[common], help="Run full plugin, MCP, hook, CLI, and minimal-PATH diagnostics")

    p_hook = sub.add_parser("hook", parents=[common], help="Internal lifecycle hook entrypoint")
    p_hook.add_argument("event", choices=("session-start", "pre-invocation", "pre-tool-use", "post-tool-use", "stop"))
    p_hook.add_argument("--platform", choices=("antigravity", "claude", "cursor"), default="antigravity")

    p_http = sub.add_parser("mcp-http", parents=[common], help="Start Streamable HTTP MCP bridge for remote ChatGPT/Claude connectors")
    p_http.add_argument("--host", default="127.0.0.1")
    p_http.add_argument("--port", type=int, default=8765)
    return parser


def _clean_remainder(items: Optional[List[str]]) -> Optional[List[str]]:
    if items is None:
        return None
    return items[1:] if items and items[0] == "--" else items


def _dispatch_args(ns: argparse.Namespace) -> Any:
    cwd = ns.cwd
    tool_map: Dict[str, Any] = {
        "map": ("anvil_map", {"cwd": cwd, "max_files": getattr(ns, "max_files", 30), "focus": getattr(ns, "focus", None)}),
        "quality": ("anvil_quality", {"cwd": cwd, "scope": getattr(ns, "scope", "diff"), "base_ref": getattr(ns, "base_ref", None)}),
        "security": ("anvil_security", {"cwd": cwd, "include_tier1": not getattr(ns, "no_tier1", False)}),
        "uat": (
            "anvil_uat",
            {
                "action": getattr(ns, "action", "status"),
                "cwd": cwd,
                "title": getattr(ns, "title", ""),
                "name": getattr(ns, "name", "check"),
                "url": getattr(ns, "url", ""),
                "method": getattr(ns, "method", "GET"),
                "check_id": getattr(ns, "check_id", ""),
                "journey": getattr(ns, "journey", "core"),
                "outcome": getattr(ns, "outcome", "FAIL"),
                "evidence_path": getattr(ns, "evidence_path", ""),
                "summary": getattr(ns, "summary", ""),
                "description": getattr(ns, "description", ""),
                "spec_path": getattr(ns, "spec_path", "SPEC.md"),
                "command": _clean_remainder(getattr(ns, "cmd_args", [])) or [],
            },
        ),
        "ship": (
            "anvil_ship",
            {
                "action": getattr(ns, "action", "preflight"),
                "cwd": cwd,
                "version": getattr(ns, "set_version", None),
                "since": getattr(ns, "since", None),
                "require_clean_git": not getattr(ns, "allow_dirty", False),
                "smoke_command": _clean_remainder(getattr(ns, "smoke_cmd", None)),
            },
        ),
        "market": ("anvil_market", {"action": getattr(ns, "action", "audit"), "cwd": cwd, "product_name": getattr(ns, "product_name", None)}),
        "state": (
            "anvil_state",
            {
                "action": getattr(ns, "action", "status"),
                "cwd": cwd,
                "task": getattr(ns, "task", ""),
                "title": getattr(ns, "title", ""),
                "body": getattr(ns, "body", ""),
                "query": getattr(ns, "query", ""),
                "tags": getattr(ns, "tags", []),
                "content": getattr(ns, "content", ""),
                "source_stage": getattr(ns, "source_stage", "maintain"),
                "severity": getattr(ns, "severity", "medium"),
                "evidence": getattr(ns, "evidence", ""),
            },
        ),
        "doctor": ("anvil_doctor", {"cwd": cwd}),
    }
    return tool_map[ns.cmd]


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    ns = parser.parse_args(argv)
    if ns.version:
        sys.stdout.write(f"anvil {VERSION}\n")
        return 0
    if not ns.cmd:
        parser.print_help()
        return 0
    if ns.cmd == "hook":
        return run_hook_cli(ns.event, ns.platform)
    if ns.cmd == "mcp-http":
        http_argv = ["--host", ns.host, "--port", str(ns.port)]
        if ns.data_dir:
            http_argv.extend(["--data-dir", ns.data_dir])
        return run_mcp_http_cli(http_argv)

    data_dir = resolve_data_dir(ns.data_dir)
    tname, targs = _dispatch_args(ns)
    res = dispatch_tool(tname, targs, data_dir)
    _print_json(res)
    return 1 if res.get("status") in ("fail", "error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
