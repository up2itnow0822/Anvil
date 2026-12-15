"""Diagnostics engine: validates plugin invariants, minimal-PATH, live MCP handshake, hooks, CLIs, and skills."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from .. import VERSION
from ..common import find_cli, resolve_data_dir, run_proc
from .doctor_hosts import inspect_host
from .doctor_layout import CHATGPT, CLAUDE, CODEX, DESKTOP, FULL, HOOKS, check_layout, distribution, valid_tools

MULTI_TOOL_IGNORED_FILES = frozenset({".mcp.json", "mcp.json", "AGENTS.md", "hooks/hooks.json"})

TIER1_CLIS = (
    "git", "gh", "jq", "python3", "node", "npm", "uv", "cargo",
    "ruff", "bandit", "shellcheck", "docker", "semgrep", "gitleaks",
    "trivy", "osv-scanner", "playwright", "biome", "eslint", "tsc", "pyright", "agy", "claude",
)

ALLOWED_PROTOJSON_KEYS = {
    "session-start": {"injectSteps"},
    "pre-invocation": {"injectSteps", "terminationBehavior"},
    "pre-tool-use": {"decision", "reason", "overwrite", "permissionOverrides"},
    "post-tool-use": {"overwriteResult"},
    "stop": {"decision", "reason"},
}


def _skip(edition: str, feature: str) -> Dict[str, Any]:
    if edition in ("antigravity", "claude", "cursor"):
        return {"pass": True, "skipped": True, "detail": f"Checking the {edition} installation only"}
    return {"pass": True, "skipped": True, "detail": f"{edition} does not ship {feature}"}


def _is_blocking_agy_finding(finding: Dict[str, Any], manifest: str) -> bool:
    sev, fname = finding.get("severity", ""), finding.get("file", "")
    if sev == "error":
        return True
    if sev != "warning" or fname in MULTI_TOOL_IGNORED_FILES:
        return False
    return not (fname == "plugin.json" and manifest != "plugin.json")


def _check_agy_validate(root: Path) -> Dict[str, Any]:
    agy = shutil.which("agy")
    if not agy:
        return {"available": False, "pass": True, "detail": "agy CLI not on PATH"}
    code, out, err = run_proc([agy, "plugin", "validate", "--json", str(root)], timeout=15)
    if not out.strip():
        return {"available": True, "pass": False, "detail": err.strip() or f"exit {code}"}
    try:
        data = json.loads(out)
    except ValueError:
        return {"available": True, "pass": False, "detail": f"Unparseable agy validate JSON: {out[:200]}"}
    manifest = data.get("manifest", "")
    findings = data.get("findings") or []
    blocking = [f for f in findings if _is_blocking_agy_finding(f, manifest)]
    return {
        "available": True,
        "pass": len(blocking) == 0 and data.get("agentPluginsSpec") is False,
        "manifest": manifest,
        "agentPluginsSpec": data.get("agentPluginsSpec"),
        "components": data.get("components"),
        "blocking_findings": blocking,
        "all_findings_count": len(findings),
    }


def _probe_env(root: Path, data_dir: Path) -> Dict[str, str]:
    env = {
        "HOME": str(data_dir), "PATH": "/usr/bin:/bin", "PLUGIN_ROOT": str(root),
        "PLUGIN_DATA": str(data_dir), "PYTHONDONTWRITEBYTECODE": "1", "ANVIL_PYTHON": sys.executable,
    }
    if os.name == "nt":
        system_root = os.environ["SystemRoot"]
        system32 = Path(system_root) / "System32"
        env.update({
            "SystemRoot": system_root, "ComSpec": str(system32 / "cmd.exe"),
            "PATH": str(system32), "USERPROFILE": str(data_dir),
        })
        for key in ("TEMP", "TMP"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def _probe_command(root: Path, script: str) -> List[str]:
    if os.name == "nt":
        # Use a fixed relative command with cwd=root. Keep user paths out of cmd's parser.
        return [str(Path(os.environ["SystemRoot"]) / "System32/cmd.exe"), "/d", "/c", f"scripts\\run-{script}.cmd"]
    return ["/bin/sh", str(root / "scripts" / f"run-{script}.sh")]


def _check_minimal_path(root: Path, data_dir: Path, edition: str) -> Dict[str, Any]:
    env = _probe_env(root, data_dir)
    command = _probe_command(root, "cli")
    if os.name == "nt" and edition in (DESKTOP, CHATGPT):
        command = [sys.executable, "-m", "server.cli"]
    t0 = time.monotonic()
    code, out, err = run_proc([*command, "--version"], cwd=root, timeout=10, env=env)
    return {
        "pass": code == 0 and out.strip() == f"anvil {VERSION}",
        "exit_code": code,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "output": out.strip(),
        "stderr": err.strip()[:200],
    }


def _evaluate_mcp_responses(stdout: str, rc: int, elapsed_ms: int) -> Dict[str, Any]:
    report = {"pass": False, "exit_code": rc, "duration_ms": elapsed_ms}
    try:
        frames = [json.loads(line) for line in stdout.splitlines()]
    except ValueError:
        return {**report, "error": "Non-JSON output emitted on MCP stdout"}
    if len(frames) != 3 or not all(_valid_response(frame, i) for i, frame in enumerate(frames, 1)):
        return {**report, "error": "Expected initialize, tools/list and ping responses"}
    init, listing, ping = (frame["result"] for frame in frames)
    tools = listing.get("tools")
    if not valid_tools(tools):
        return {**report, "error": "Expected all eight Anvil tools"}
    info = {"name": "anvil-core", "version": VERSION}
    proto = init.get("protocolVersion")
    ok = rc == 0 and proto == "2025-06-18" and init.get("serverInfo") == info and ping == {}
    return {
        **report, "pass": ok, "tool_count": len(tools), "tool_names": [t["name"] for t in tools],
        "protocol_version": proto,
    }


def _valid_response(frame: Any, expected: int) -> bool:
    return (
        isinstance(frame, dict) and frame.get("jsonrpc") == "2.0" and "error" not in frame
        and type(frame.get("id")) is int and frame["id"] == expected and isinstance(frame.get("result"), dict)
    )


def _check_live_mcp_handshake(root: Path, data_dir: Path, edition: str) -> Dict[str, Any]:
    env = _probe_env(root, data_dir)
    # Check declarations separately. Never execute commands supplied by a manifest.
    command = _probe_command(root, "mcp")
    if edition == DESKTOP:
        env["PYTHONPATH"] = str(root)
        command = [sys.executable, "-u", "-m", "server.mcp_server"]
    elif edition == CODEX and os.name != "nt":
        command = ["sh", "./scripts/run-mcp.sh"]
    elif edition == CLAUDE and os.name != "nt":
        command.extend(["--data-dir", str(data_dir)])
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "anvil-doctor", "version": "1.0.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            command, cwd=root,
            input="\n".join(json.dumps(r) for r in reqs) + "\n",
            capture_output=True, text=True, timeout=10, env=env, check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"pass": False, "error": str(exc)}
    return _evaluate_mcp_responses(proc.stdout, proc.returncode, int((time.monotonic() - t0) * 1000))


def _claude_result(ev: str, code: int, result: Dict[str, Any]) -> bool:
    output = result.get("hookSpecificOutput", {})
    if not isinstance(output, dict):
        return False
    if ev == "pre-tool-use":
        return code == 2 and output.get("hookEventName") == "PreToolUse" and output.get("permissionDecision") == "deny"
    if ev == "session-start":
        return code == 0 and output.get("hookEventName") == "SessionStart" and bool(output.get("additionalContext"))
    return code == 0 and result == {}


def _hook_result(ev: str, host: str, code: int, result: Any) -> bool:
    if not isinstance(result, dict):
        return False
    if host == "claude":
        return _claude_result(ev, code, result)
    if host == "cursor":
        if ev == "pre-tool-use":
            return code == 0 and result.get("permission") == "deny" and bool(result.get("userMessage"))
        return code == 0 and result == {"permission": "allow"}
    if code != 0 or not result.keys() <= ALLOWED_PROTOJSON_KEYS[ev]:
        return False
    if ev == "pre-tool-use":
        return result.get("decision") == "deny"
    if ev == "session-start":
        return bool(result.get("injectSteps"))
    return result == {}


def _run_one_hook_case(root: Path, env: Dict[str, str], ev: str, payload: Dict[str, Any], host: str) -> Dict[str, Any]:
    t0 = time.monotonic()
    command = [*_probe_command(root, "hook"), ev]
    if host != "antigravity":
        command.extend(["--platform", host])
    code, out, err = run_proc(command, cwd=root, timeout=8, env=env, stdin_text=json.dumps(payload))
    ms = int((time.monotonic() - t0) * 1000)
    try:
        passed = _hook_result(ev, host, code, json.loads(out))
    except ValueError:
        passed, err = False, "invalid json"
    return {"event": ev, "pass": passed, "exit_code": code, "duration_ms": ms, "stderr": err.strip()[:120]}


def _hook_payload(name: str, base: Dict[str, Any], claude: bool) -> Dict[str, Any]:
    payload = {**base, "hook_event_name" if claude else "hookEventName": name}
    if name == "PreInvocation":
        payload["invocationNum"] = 1
    elif name in ("PreToolUse", "PostToolUse"):
        cmd = "git push --force origin main" if name == "PreToolUse" else "echo hi"
        if claude:
            payload.update(tool_name="Bash", tool_input={"command": cmd})
        else:
            payload["toolCall"] = {"id": "t1", "name": "run_command", "args": {"CommandLine": cmd}}
    elif name == "Stop" and not claude:
        payload.update(continuationActive=True, terminationReason="NO_TOOL_CALL", fullyIdle=True)
    return payload


def _hook_cases(host: str, data_dir: Path) -> Dict[str, Dict[str, Any]]:
    if host == "cursor":
        return {
            "pre-tool-use": {"cwd": str(data_dir), "command": "git push --force origin main"},
            "post-tool-use": {"cwd": str(data_dir), "file_path": str(data_dir / "example.txt"), "edits": []},
        }
    claude = host == "claude"
    base = {"cwd": str(data_dir), "session_id" if claude else "conversationId": "doc-1"}
    return {
        event: _hook_payload(name, base, claude) for name, event in HOOKS.items()
        if not (claude and name == "PreInvocation")
    }


def _check_synthetic_hooks(root: Path, data_dir: Path, host: str) -> Dict[str, Any]:
    env = _probe_env(root, data_dir)
    env["ANVIL_SKIP_LIVE_GH"] = "1"
    results = [
        _run_one_hook_case(root, env, event, payload, host)
        for event, payload in _hook_cases(host, data_dir).items()
    ]
    return {"pass": all(r["pass"] for r in results), "cases": results}


def _audit_local_skills() -> Dict[str, Any]:
    skills_dir = Path.home() / ".agents" / "skills"
    broken: List[str] = []
    if skills_dir.is_dir():
        for name in ("review-security", "review-bugbot", "review"):
            sf = skills_dir / name / "SKILL.md"
            if sf.is_file():
                txt = sf.read_text(encoding="utf-8", errors="ignore")
                if "security-review" in txt or "bugbot" in txt:
                    broken.append(str(sf))
    return {"broken_top_level_skills": broken}


def _check_claude_validate(root: Path) -> Dict[str, Any]:
    claude = shutil.which("claude")
    if not claude:
        return {"available": False, "pass": True, "detail": "claude CLI not on PATH"}
    code, out, err = run_proc([claude, "plugin", "validate", str(root)], timeout=15)
    return {"available": True, "pass": code == 0, "exit_code": code, "detail": "Validation passed" if code == 0 else (out + err).strip()[-200:]}


def _database_uri(path: Path, scratch: Path) -> str:
    # A live WAL must be read through SQLite so committed frames remain visible.
    # On a closed database even mode=ro may create sidecars or fail without them.
    sidecars = [path.with_name(path.name + suffix) for suffix in ("-wal", "-shm", "-journal")]
    before = path.stat()
    if any(p.exists() for p in sidecars):
        return path.resolve().as_uri() + "?mode=ro"
    snapshot = scratch / "retained.sqlite"
    shutil.copyfile(path, snapshot)
    after = path.stat()
    changed = (
        not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns
        or before.st_mtime_ns != after.st_mtime_ns or before.st_size != after.st_size
    )
    if changed or any(p.exists() for p in sidecars):
        return path.resolve().as_uri() + "?mode=ro"
    return snapshot.resolve().as_uri() + "?mode=ro&immutable=1"


def _check_sqlite_health(data_dir: Path, scratch: Path) -> Dict[str, Any]:
    db_path = data_dir / "state.sqlite"
    if not db_path.exists():
        return {"pass": True, "exists": False, "detail": "state.sqlite not yet created"}
    if not db_path.is_file():
        return {"pass": False, "exists": True, "error": "state.sqlite is not a regular file"}
    try:
        uri = _database_uri(db_path, scratch)
        with closing(sqlite3.connect(uri, uri=True, timeout=3.0)) as conn:
            chk = conn.execute("PRAGMA quick_check").fetchone()
            table_queries = (
                ("receipts", "SELECT count(*) FROM receipts"),
                ("handoffs", "SELECT count(*) FROM handoffs"),
                ("solutions", "SELECT count(*) FROM solutions"),
                ("feedback_queue", "SELECT count(*) FROM feedback_queue"),
            )
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = [name for name, _ in table_queries if name not in tables]
            if missing:
                return {"pass": False, "exists": True, "error": "Missing tables: " + ", ".join(missing)}
            counts = {name: conn.execute(sql).fetchone()[0] for name, sql in table_queries}
            return {"pass": chk == ("ok",), "exists": True, "quick_check": chk[0] if chk else "unknown", "rows": counts}
    except (OSError, sqlite3.Error) as exc:
        return {"pass": False, "exists": True, "error": str(exc)}


def _retained_health(data_dir: Path) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="anvil-health-") as private:
        return _check_sqlite_health(data_dir, Path(private))


def verify_retained_state(data_dir: Path) -> None:
    """Reject an unhealthy retained database before either installer swaps bundles."""
    health = _retained_health(data_dir)
    if not health["pass"]:
        reason = health.get("error") or health.get("quick_check")
        sys.exit(f"anvil install: retained SQLite state failed verification: {reason}")


def _validators(root: Path, edition: str, host: str) -> Dict[str, Any]:
    agy = edition == FULL and host in ("", "antigravity")
    claude = edition == CLAUDE or (edition == FULL and host in ("", "claude"))
    return {
        "agy_validate": _check_agy_validate(root) if agy else _skip(host or edition, "an Antigravity plugin"),
        "claude_validate": _check_claude_validate(root) if claude else _skip(host or edition, "a Claude Code plugin"),
    }


def _checks(root: Path, edition: str, data_dir: Path, host: str) -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="anvil-doctor-") as tmp:
        scratch = Path(tmp)
        min_path = _check_minimal_path(root, scratch, edition)
        mcp_live = _skip(edition, "local MCP") if edition == CHATGPT else _check_live_mcp_handshake(root, scratch, edition)
        hooks_live = _skip(edition, "hooks")
        if edition in (FULL, CLAUDE):
            adapter = "claude" if edition == CLAUDE else host or "antigravity"
            hooks_live = _check_synthetic_hooks(root, scratch, adapter)
    db_health = _retained_health(data_dir)
    return {
        **_validators(root, edition, host),
        "sqlite_health": db_health,
        "minimal_path": min_path,
        "mcp_handshake": mcp_live,
        "hooks_contract": hooks_live,
    }


def _environment() -> Dict[str, Any]:
    matrix = {cli: bool(find_cli(cli)) for cli in TIER1_CLIS}
    return {
        "cli_on_path": shutil.which("anvil") or "",
        "tier1_cli_present": [k for k, v in matrix.items() if v],
        "tier1_cli_missing": [k for k, v in matrix.items() if not v],
        "local_skills_advisory": _audit_local_skills(),
    }


def run_doctor(cwd: Optional[str] = None, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    # cwd describes a project. Only probe launchers belonging to this runtime.
    root = Path(__file__).resolve().parents[2]
    edition = distribution(root)
    d_dir = resolve_data_dir(str(data_dir) if data_dir else None)
    layout = check_layout(root, edition)
    host = inspect_host(root, Path.home(), layout["issues"]) if edition == FULL else ""
    layout["pass"] = not layout["issues"]
    checks = {"invariants": layout, **_checks(root, edition, d_dir, host)}
    mcp_live = checks["mcp_handshake"]
    environment = _environment()
    present = len(environment["tier1_cli_present"])
    overall = all(check["pass"] for check in checks.values())
    mcp_summary = "skipped" if mcp_live.get("skipped") else f"{mcp_live.get('tool_count', 0)} tools"
    return {
        "distribution": edition,
        **({"host": host} if host else {}),
        "status": "pass" if overall else "fail",
        "plugin_root": str(root),
        "data_dir": str(d_dir),
        **checks,
        **environment,
        "summary": f"Anvil doctor {'PASS' if overall else 'FAIL'} ({edition}, root={root.name}, MCP={mcp_summary}, Tier1={present}/{len(TIER1_CLIS)} CLIs).",
    }
