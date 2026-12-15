"""Require a doctor report for the intended installation before accepting its exit code."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any


def complete_pass(report: dict[str, Any], target: str) -> bool:
    if report.get("distribution") != "full":
        return False
    if target in ("antigravity", "claude", "cursor") and report.get("host") != target:
        return False
    for name in ("invariants", "minimal_path", "mcp_handshake", "hooks_contract", "sqlite_health"):
        check = report.get(name)
        if not isinstance(check, dict) or check.get("pass") is not True or check.get("skipped"):
            return False
    return True


def verify(target: str, root: Path, data: Path, code: str) -> int:
    try:
        report = json.load(sys.stdin)
        if (
            isinstance(report, dict) and report.get("status") in ("pass", "fail")
            and code == ("0" if report["status"] == "pass" else "1")
            and (code == "1" or complete_pass(report, target))
            and Path(report["plugin_root"]).resolve() == root.resolve()
            and Path(report["data_dir"]).resolve() == data.expanduser().resolve()
        ):
            print(json.dumps(report, indent=2))
            return int(code)
    except (KeyError, TypeError, ValueError, OSError, RuntimeError):
        pass

    launcher = "server/cli.py" if os.name == "nt" else "scripts/run-cli.sh"
    error = f"{launcher} did not return a complete doctor report for {target}. Check the installed version."
    if not root.is_dir():
        error = "Anvil is not installed"
    print(json.dumps({"status": "fail", "host": target, "plugin_root": str(root), "error": error}))
    return 1


if __name__ == "__main__":
    host, bundle, state, status = sys.argv[1:]
    sys.exit(verify(host, Path(bundle), Path(state), status))
