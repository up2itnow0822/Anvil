"""Auto-detected Tier 1 quality and security CLI adapters (ruff, biome, eslint, tsc, pyright, shellcheck, bandit, semgrep, gitleaks, osv-scanner)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..common import find_cli, run_proc

TSC_ERR_RE = re.compile(r"^(.+?)\((\d+),\d+\):\s+error\s+(TS\d+):\s+(.+)$")


def _rel(repo: Path, raw_name: str) -> str:
    try:
        return str(Path(raw_name).resolve().relative_to(repo))
    except ValueError:
        return raw_name


def _run_json_cmd(cmd: List[str], repo: Path, timeout: int = 15, ok_codes: Tuple[int, ...] = (0, 1)) -> Optional[Any]:
    code, out, _ = run_proc(cmd, cwd=repo, timeout=timeout)
    if code not in ok_codes or not out.strip():
        return None
    try:
        return json.loads(out)
    except ValueError:
        return None


def _run_ruff(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    py_targets = [str(f) for f in files if f.suffix == ".py"]
    exe = find_cli("ruff", repo)
    if not exe or not py_targets:
        return False, []
    items = _run_json_cmd([exe, "check", "--output-format", "json", *py_targets[:60]], repo)
    if not isinstance(items, list):
        return True, []
    return True, [
        {"rule": f"ruff:{it.get('code', 'lint')}", "severity": "medium", "file": _rel(repo, it.get("filename", "")), "line": (it.get("location") or {}).get("row", 1), "message": it.get("message", "Ruff issue"), "remediation": "Run `ruff check --fix`."}
        for it in items[:30]
    ]


def _run_biome(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    js_targets = [str(f) for f in files if f.suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs")]
    exe = find_cli("biome", repo)
    if not exe or not js_targets:
        return False, []
    data = _run_json_cmd([exe, "check", "--reporter=json", *js_targets[:40]], repo)
    diags = (data.get("diagnostics") or [])[:20] if isinstance(data, dict) else []
    return True, [
        {"rule": f"biome:{d.get('category', 'lint')}", "severity": "high" if d.get("severity") == "error" else "medium", "file": _rel(repo, ((d.get("location") or {}).get("path") or {}).get("file", "")), "line": 1, "message": d.get("description", "Biome diagnostic"), "remediation": "Run `biome check --write`."}
        for d in diags
    ]


def _run_eslint(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    js_targets = [str(f) for f in files if f.suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs")]
    exe = find_cli("eslint", repo)
    if not exe or not js_targets:
        return False, []
    entries = _run_json_cmd([exe, "--format", "json", *js_targets[:40]], repo)
    if not isinstance(entries, list):
        return True, []
    findings: List[Dict[str, Any]] = []
    for ent in entries:
        fname = _rel(repo, ent.get("filePath", ""))
        for msg in (ent.get("messages") or [])[:8]:
            findings.append({"rule": f"eslint:{msg.get('ruleId') or 'lint'}", "severity": "high" if msg.get("severity") == 2 else "medium", "file": fname, "line": msg.get("line", 1), "message": msg.get("message", "ESLint issue"), "remediation": "Fix ESLint finding."})
    return True, findings[:25]


def _run_tsc(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    if not (repo / "tsconfig.json").is_file() or not any(f.suffix in (".ts", ".tsx") for f in files):
        return False, []
    exe = find_cli("tsc", repo)
    if not exe:
        return False, []
    code, out, _ = run_proc([exe, "--noEmit", "--pretty", "false"], cwd=repo, timeout=20)
    if code == 0:
        return True, []
    findings: List[Dict[str, Any]] = []
    for ln in out.splitlines()[:25]:
        m = TSC_ERR_RE.match(ln.strip())
        if m:
            findings.append({"rule": f"tsc:{m.group(3)}", "severity": "high", "file": _rel(repo, m.group(1)), "line": int(m.group(2)), "message": m.group(4), "remediation": "Fix TypeScript type error."})
    return True, findings


def _run_pyright(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    py_targets = [str(f) for f in files if f.suffix == ".py"]
    exe = find_cli("pyright", repo)
    if not exe or not py_targets:
        return False, []
    data = _run_json_cmd([exe, "--outputjson", *py_targets[:40]], repo, timeout=20)
    diags = (data.get("generalDiagnostics") or [])[:20] if isinstance(data, dict) else []
    return True, [
        {"rule": f"pyright:{d.get('rule', 'type')}", "severity": "high" if d.get("severity") == "error" else "medium", "file": _rel(repo, d.get("file", "")), "line": ((d.get("range") or {}).get("start") or {}).get("line", 0) + 1, "message": d.get("message", "Pyright issue"), "remediation": "Fix static type error."}
        for d in diags
    ]


def run_tier1_quality_linters(repo: Path, target_files: List[Path]) -> Tuple[List[str], List[Dict[str, Any]]]:
    used: List[str] = []
    findings: List[Dict[str, Any]] = []
    for name, fn in (("ruff", _run_ruff), ("biome", _run_biome), ("eslint", _run_eslint), ("tsc", _run_tsc), ("pyright", _run_pyright)):
        ok, items = fn(repo, target_files)
        if ok:
            used.append(name)
            findings.extend(items)
    return used, findings


def _run_shellcheck(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    sh_files = [str(f) for f in files if f.suffix == ".sh"]
    exe = find_cli("shellcheck", repo)
    if not exe or not sh_files:
        return False, []
    items = _run_json_cmd([exe, "-f", "json", "-S", "warning", *sh_files[:30]], repo)
    if not isinstance(items, list):
        return True, []
    return True, [
        {"rule": f"shellcheck:SC{it.get('code', '')}", "severity": "high" if it.get("level") == "error" else "medium", "owasp": "A03:ShellSafety", "file": _rel(repo, it.get("file", "")), "line": it.get("line", 1), "message": it.get("message", "ShellCheck issue"), "remediation": "Quote variables and handle errors cleanly."}
        for it in items[:20]
    ]


def _run_bandit(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    py_files = [str(f) for f in files if f.suffix == ".py"]
    exe = find_cli("bandit", repo)
    if not exe or not py_files:
        return False, []
    data = _run_json_cmd([exe, "-f", "json", "-ll", "-q", *py_files[:60]], repo, timeout=20)
    results = (data.get("results") or [])[:20] if isinstance(data, dict) else []
    skip = {"B101", "B404", "B603"}
    return True, [
        {"rule": f"bandit:{it.get('test_id', '')}", "severity": str(it.get("issue_severity", "MEDIUM")).lower(), "owasp": "OWASP:Bandit", "file": _rel(repo, it.get("filename", "")), "line": it.get("line_number", 1), "message": it.get("issue_text", "Bandit finding"), "remediation": it.get("more_info", "Address flagged pattern.")}
        for it in results if it.get("test_id") not in skip
    ]


def _run_semgrep(repo: Path, files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    exe = find_cli("semgrep", repo)
    if not exe or not files:
        return False, []
    data = _run_json_cmd([exe, "scan", "--config", "auto", "--json", "--quiet", str(repo)], repo, timeout=25)
    res = (data.get("results") or [])[:20] if isinstance(data, dict) else []
    sev_map = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}
    return True, [
        {"rule": f"semgrep:{r.get('check_id', 'rule')}", "severity": sev_map.get(str((r.get("extra") or {}).get("severity", "WARNING")).upper(), "medium"), "owasp": "OWASP:Semgrep", "file": _rel(repo, r.get("path", "")), "line": (r.get("start") or {}).get("line", 1), "message": (r.get("extra") or {}).get("message", "Semgrep finding"), "remediation": "Fix flagged pattern and verify with fp-check."}
        for r in res
    ]


def _run_gitleaks(repo: Path, _files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    exe = find_cli("gitleaks", repo)
    if not exe:
        return False, []
    leaks = _run_json_cmd([exe, "detect", "--no-git", "--report-format", "json", "--report-path", "-", "--source", str(repo)], repo, timeout=20, ok_codes=(1,))
    if not isinstance(leaks, list):
        return True, []
    return True, [
        {"rule": f"gitleaks:{lk.get('RuleID', 'secret')}", "severity": "critical", "owasp": "A02:Secrets", "file": _rel(repo, lk.get("File", "")), "line": lk.get("StartLine", 1), "message": lk.get("Description", "Gitleaks secret detected"), "remediation": "Rotate secret and move to environment/secret manager."}
        for lk in leaks[:15]
    ]


def _extract_osv_findings(repo: Path, groups: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    for grp in groups[:10]:
        src = _rel(repo, (grp.get("source") or {}).get("path", "lockfile"))
        for pkg in (grp.get("packages") or [])[:8]:
            pname = (pkg.get("package") or {}).get("name", "dep")
            for v in (pkg.get("vulnerabilities") or [])[:4]:
                findings.append({"rule": f"osv:{v.get('id', 'CVE')}", "severity": "high", "owasp": "A06:VulnerableComponents", "file": src, "line": 1, "message": f"{pname}: {v.get('summary', v.get('id', 'CVE'))}", "remediation": "Upgrade vulnerable dependency."})
    return findings[:20]


def _run_osv_scanner(repo: Path, _files: List[Path]) -> Tuple[bool, List[Dict[str, Any]]]:
    exe = find_cli("osv-scanner", repo)
    if not exe:
        return False, []
    data = _run_json_cmd([exe, "--format", "json", "-r", str(repo)], repo, timeout=25)
    groups = data.get("results") if isinstance(data, dict) else None
    return True, _extract_osv_findings(repo, groups) if isinstance(groups, list) else []


def run_tier1_security_scanners(repo: Path, files: List[Path]) -> Tuple[List[str], List[Dict[str, Any]]]:
    used: List[str] = []
    findings: List[Dict[str, Any]] = []
    for name, fn in (("shellcheck", _run_shellcheck), ("bandit", _run_bandit), ("semgrep", _run_semgrep), ("gitleaks", _run_gitleaks), ("osv-scanner", _run_osv_scanner)):
        ok, items = fn(repo, files)
        if ok:
            used.append(name)
            findings.extend(items)
    return used, findings
