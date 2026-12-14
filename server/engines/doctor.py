"""Diagnostics engine: validates plugin invariants, minimal-PATH, live MCP handshake, hooks, CLIs, and skills."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import find_cli, plugin_root, resolve_data_dir, run_proc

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


def _check_rule_cap(root: Path) -> List[str]:
    rule_path = root / "rules" / "AGENTS.md"
    if not rule_path.is_file():
        return ["Missing rules/AGENTS.md"]
    issues: List[str] = []
    raw = rule_path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        issues.append("rules/AGENTS.md has UTF-8 BOM")
    lines = raw.decode("utf-8", errors="replace").splitlines()
    if len(lines) > 80 or len(raw) > 3500:
        issues.append(f"Invariant I-1 violated: rules/AGENTS.md is {len(lines)} lines / {len(raw)} bytes (max 80 / 3500)")
    return issues


def _check_single_mcp_server(name: str, scfg: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    if scfg.get("variables"):
        issues.append(f"Invariant I-2 violated: mcpServers.{name} declares variables")
    env = scfg.get("env") or {}
    if "PLUGIN_ROOT" in env or "PLUGIN_DATA" in env:
        issues.append(f"mcpServers.{name}.env must not duplicate PLUGIN_ROOT/PLUGIN_DATA")
    tools = scfg.get("tools") or {}
    eager = sum(1 for t in tools.values() if isinstance(t, dict) and t.get("eager"))
    if eager > 3:
        issues.append(f"Invariant I-2 violated: {eager} eager tools (>3)")
    return issues


def _check_mcp_config_invariants(root: Path) -> List[str]:
    mcp_path = root / "mcp_config.json"
    if not mcp_path.is_file():
        return ["Missing mcp_config.json"]
    try:
        servers = (json.loads(mcp_path.read_text(encoding="utf-8")).get("mcpServers")) or {}
    except ValueError as exc:
        return [f"Invalid mcp_config.json: {exc}"]
    issues: List[str] = []
    for name, scfg in servers.items():
        issues.extend(_check_single_mcp_server(name, scfg))
    return issues


def _check_static_invariants(root: Path) -> Dict[str, Any]:
    issues = _check_rule_cap(root) + _check_mcp_config_invariants(root)
    if (root / "plugin.json").exists():
        issues.append("Invariant I-9 violated: root plugin.json present (use .antigravity-plugin/plugin.json)")
    if not (root / ".antigravity-plugin" / "plugin.json").is_file():
        issues.append("Missing .antigravity-plugin/plugin.json")
    scripts = ("scripts/run-mcp.sh", "scripts/run-hook.sh", "scripts/run-cli.sh", "scripts/install.sh", "bin/anvil")
    if os.name == "nt":
        scripts = ("scripts/run-mcp.cmd", "scripts/run-hook.cmd", "scripts/run-cli.cmd",
                   "scripts/run-python.cmd", "scripts/install.ps1")
    for script in scripts:
        sp = root / script
        if not sp.is_file():
            issues.append(f"Missing {script}")
        elif os.name != "nt" and not os.access(sp, os.X_OK):
            issues.append(f"{script} is not executable (chmod 0755 required)")
    return {"pass": len(issues) == 0, "issues": issues}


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


def _probe_env(root: Path, data_dir: Optional[Path] = None) -> Dict[str, str]:
    env = {"HOME": str(Path.home()), "PATH": "/usr/bin:/bin", "PLUGIN_ROOT": str(root)}
    if data_dir:
        env["PLUGIN_DATA"] = str(data_dir)
    if os.name == "nt":
        system_root = os.environ["SystemRoot"]
        system32 = Path(system_root) / "System32"
        env.update({
            "SystemRoot": system_root, "ComSpec": str(system32 / "cmd.exe"),
            "PATH": str(system32), "USERPROFILE": str(Path.home()),
            "ANVIL_PYTHON": sys.executable,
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


def _check_minimal_path(root: Path) -> Dict[str, Any]:
    env = _probe_env(root)
    t0 = time.monotonic()
    code, out, err = run_proc([*_probe_command(root, "cli"), "--version"], cwd=root, timeout=10, env=env)
    return {
        "pass": code == 0 and "anvil" in out.lower(),
        "exit_code": code,
        "duration_ms": int((time.monotonic() - t0) * 1000),
        "output": out.strip(),
        "stderr": err.strip()[:200],
    }


def _parse_ndjson_lines(stdout: str) -> Optional[List[Dict[str, Any]]]:
    parsed: List[Dict[str, Any]] = []
    for ln in stdout.splitlines():
        if not ln.strip():
            continue
        try:
            parsed.append(json.loads(ln))
        except ValueError:
            return None
    return parsed


def _evaluate_mcp_responses(parsed: List[Dict[str, Any]], rc: int, elapsed_ms: int) -> Dict[str, Any]:
    by_id = {m["id"]: m.get("result", {}) for m in parsed if "id" in m}
    proto = by_id.get(1, {}).get("protocolVersion")
    tools = by_id.get(2, {}).get("tools", [])
    ok = (rc == 0) and bool(proto) and (by_id.get(3) == {}) and (len(tools) == 8)
    return {
        "pass": ok, "exit_code": rc, "duration_ms": elapsed_ms,
        "tool_count": len(tools), "tool_names": [t.get("name") for t in tools],
        "protocol_version": proto,
    }


def _check_live_mcp_handshake(root: Path, data_dir: Path) -> Dict[str, Any]:
    env = _probe_env(root, data_dir)
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "anvil-doctor", "version": "1.0.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}},
    ]
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            _probe_command(root, "mcp"), cwd=root,
            input="\n".join(json.dumps(r) for r in reqs) + "\n",
            capture_output=True, text=True, timeout=10, env=env, check=False,
        )
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"pass": False, "error": str(exc)}
    parsed = _parse_ndjson_lines(proc.stdout)
    if parsed is None:
        return {"pass": False, "error": "Non-JSON output emitted on MCP stdout"}
    return _evaluate_mcp_responses(parsed, proc.returncode, int((time.monotonic() - t0) * 1000))


def _run_one_hook_case(root: Path, env: Dict[str, str], ev: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    t0 = time.monotonic()
    code, out, err = run_proc([*_probe_command(root, "hook"), ev], cwd=root, timeout=8, env=env, stdin_text=json.dumps(payload))
    ms = int((time.monotonic() - t0) * 1000)
    try:
        parsed = json.loads(out) if out.strip() else {}
    except ValueError:
        return {"event": ev, "pass": False, "exit_code": code, "duration_ms": ms, "stderr": "invalid json"}
    keys_ok = isinstance(parsed, dict) and set(parsed.keys()).issubset(ALLOWED_PROTOJSON_KEYS[ev])
    expected_ok = (
        (ev != "pre-tool-use" or parsed.get("decision") == "deny")
        and (ev not in ("pre-invocation", "stop") or parsed == {})
    )
    return {"event": ev, "pass": code == 0 and keys_ok and expected_ok, "exit_code": code, "duration_ms": ms, "stderr": err.strip()[:120]}


def _check_synthetic_hooks(root: Path, data_dir: Path) -> Dict[str, Any]:
    env = _probe_env(root, data_dir)
    env["ANVIL_SKIP_LIVE_GH"] = "1"
    cases = (
        ("session-start", {"conversationId": "doc-1", "cwd": str(root), "hookEventName": "SessionStart"}),
        ("pre-invocation", {"conversationId": "doc-1", "cwd": str(root), "invocationNum": 1, "initialNumSteps": 4, "hookEventName": "PreInvocation"}),
        ("pre-tool-use", {"conversationId": "doc-1", "cwd": str(root), "toolCall": {"id": "t1", "name": "run_command", "args": {"CommandLine": "git push --force origin main"}}, "hookEventName": "PreToolUse"}),
        ("post-tool-use", {"conversationId": "doc-1", "cwd": str(root), "toolCall": {"id": "t2", "name": "run_command", "args": {"CommandLine": "echo hi"}}, "error": "", "hookEventName": "PostToolUse"}),
        ("stop", {"conversationId": "doc-1", "cwd": str(root), "continuationActive": True, "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "hookEventName": "Stop"}),
    )
    results = [_run_one_hook_case(root, env, ev, pl) for ev, pl in cases]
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


def _check_sqlite_health(data_dir: Path) -> Dict[str, Any]:
    import sqlite3

    db_path = data_dir / "state.sqlite"
    if not db_path.is_file():
        return {"pass": True, "exists": False, "detail": "state.sqlite not yet created"}
    conn = sqlite3.connect(str(db_path), timeout=3.0)
    try:
        chk = conn.execute("PRAGMA quick_check").fetchone()
        ok = bool(chk and chk[0] == "ok")
        table_queries = (
            ("receipts", "SELECT count(*) FROM receipts"),
            ("handoffs", "SELECT count(*) FROM handoffs"),
            ("solutions", "SELECT count(*) FROM solutions"),
            ("feedback_queue", "SELECT count(*) FROM feedback_queue"),
        )
        counts = {name: conn.execute(sql).fetchone()[0] for name, sql in table_queries}
        return {"pass": ok, "exists": True, "quick_check": chk[0] if chk else "unknown", "rows": counts}
    except sqlite3.Error as exc:
        return {"pass": False, "exists": True, "error": str(exc)}
    finally:
        conn.close()


def run_doctor(cwd: Optional[str] = None, data_dir: Optional[Path] = None) -> Dict[str, Any]:
    root = plugin_root()
    if cwd and (Path(cwd).expanduser().resolve() / ".antigravity-plugin" / "plugin.json").is_file():
        root = Path(cwd).expanduser().resolve()
    d_dir = resolve_data_dir(str(data_dir) if data_dir else None)

    invariants = _check_static_invariants(root)
    agy_val = _check_agy_validate(root)
    claude_val = _check_claude_validate(root)
    min_path = _check_minimal_path(root)
    mcp_live = _check_live_mcp_handshake(root, d_dir)
    hooks_live = _check_synthetic_hooks(root, d_dir)
    db_health = _check_sqlite_health(d_dir)
    cli_matrix = {cli: bool(find_cli(cli)) for cli in TIER1_CLIS}
    overall = all((invariants["pass"], agy_val["pass"], claude_val["pass"], min_path["pass"], mcp_live["pass"], hooks_live["pass"], db_health["pass"]))
    return {
        "status": "pass" if overall else "fail",
        "plugin_root": str(root),
        "data_dir": str(d_dir),
        "cli_on_path": shutil.which("anvil") or "",
        "invariants": invariants,
        "agy_validate": agy_val,
        "claude_validate": claude_val,
        "sqlite_health": db_health,
        "minimal_path": min_path,
        "mcp_handshake": mcp_live,
        "hooks_contract": hooks_live,
        "tier1_cli_present": [k for k, v in cli_matrix.items() if v],
        "tier1_cli_missing": [k for k, v in cli_matrix.items() if not v],
        "local_skills_advisory": _audit_local_skills(),
        "summary": f"Anvil doctor {'PASS' if overall else 'FAIL'} (root={root.name}, MCP={mcp_live.get('tool_count', 0)} tools, Tier1={sum(cli_matrix.values())}/{len(cli_matrix)} CLIs).",
    }
