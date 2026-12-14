"""OWASP 2025/ASVS/Agentic static security scanner + Tier 1 auto-merge adapters."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..common import detect_secrets, git_head_sha, iter_source_files, resolve_repo_root
from ..state_db import StateDB
from .edit_guard import _is_anvil_detector_file
from .security_ast import scan_agentic_surface, scan_dependencies, scan_python_ast
from .tier1_adapters import run_tier1_security_scanners

SCAN_EXTS = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rs",
    ".sh", ".yml", ".yaml", ".json", ".toml", ".md", ".env",
)

TEXT_SINK_RULES: Tuple[Tuple[str, str, str, re.Pattern[str], str], ...] = (
    ("xss-innerhtml", "high", "A03:Injection/XSS", re.compile(r"\b(?:innerHTML|outerHTML|dangerouslySetInnerHTML|document\.write)\b"), "Use textContent or a vetted sanitizer."),
    ("js-dynamic-eval", "high", "A03:Injection", re.compile(r"(?<!\.)\b(?:eval\s*\(|new\s+Function\s*\()"), "Eliminate dynamic eval/Function."),
    ("js-child-process-exec", "high", "A03:CommandInjection", re.compile(r"\b(?:child_process\.exec|execSync)\s*\(\s*`[^`]*\$\{"), "Use `execFile`/`spawn` with an argv array instead of interpolated shell strings."),
    ("js-sql-template-literal", "critical", "A03:SQLInjection", re.compile(r"`[^`]*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM)\b[^`]*\$\{", re.IGNORECASE), "Use parameterized SQL queries instead of template-literal interpolation."),
    ("path-traversal-req", "high", "A01:PathTraversal", re.compile(r"\b(?:readFile|readFileSync|createReadStream|sendFile)\s*\([^)]*\b(?:req\.params|req\.query|req\.body)\b"), "Canonicalize with `path.resolve()` and enforce a base directory boundary."),
    ("tls-verify-disabled", "high", "A02:Crypto", re.compile(r"\b(?:rejectUnauthorized\s*:\s*false|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]?0|verify\s*=\s*False)\b"), "Keep TLS verification enabled."),
    ("shell-pipe-install", "high", "A08:SupplyChain", re.compile(r"(?:curl|wget)\s+[^\n|]+\|\s*(?:sudo\s+)?(?:sh|bash|zsh)\b"), "Download with checksum verification instead of piping to sh."),
)


def _scan_text_sinks(rel: str, text: str) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for rule_id, sev, owasp, pat, rem in TEXT_SINK_RULES:
        for m in pat.finditer(text):
            out.append({"rule": rule_id, "severity": sev, "owasp": owasp, "file": rel, "line": text.count("\n", 0, m.start()) + 1, "message": f"Security sink matched `{rule_id}`.", "remediation": rem})
    return out


def _scan_single_file(fpath: Path, rel: str) -> List[Dict[str, Any]]:
    try:
        text = fpath.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return []
    findings: List[Dict[str, Any]] = []
    if not _is_anvil_detector_file(str(fpath), ("common.py", "security.py", "security_ast.py", "test_guards_security.py")):
        for sec in detect_secrets(text):
            findings.append({"rule": f"secret:{sec['kind']}", "severity": "critical", "owasp": "A02:Secrets", "file": rel, "line": sec["line"], "message": f"Hardcoded credential ({sec['kind']}: {sec['preview']}).", "remediation": "Rotate and move to env/secret manager."})
    if fpath.suffix == ".py" and not rel.startswith("tests/"):
        findings.extend(scan_python_ast(text, rel))
    if fpath.suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".sh", ".py") and not rel.startswith("tests/"):
        if not _is_anvil_detector_file(str(fpath), ("security.py", "security_ast.py", "shell_guard.py")):
            findings.extend(_scan_text_sinks(rel, text))
    findings.extend(scan_agentic_surface(fpath, rel, text))
    return findings


def _build_security_result(repo: Path, file_count: int, tier1_used: List[str], findings: List[Dict[str, Any]]) -> Dict[str, Any]:
    crit = sum(1 for f in findings if f["severity"] == "critical")
    high = sum(1 for f in findings if f["severity"] == "high")
    med = sum(1 for f in findings if f["severity"] == "medium")
    status = "fail" if (crit + high) > 0 else ("warn" if med > 0 else "pass")
    return {
        "status": status, "head_sha": git_head_sha(repo), "files_scanned": file_count,
        "tier1_tools_merged": tier1_used, "counts": {"critical": crit, "high": high, "medium": med, "total": len(findings)},
        "findings": findings, "summary": f"Security {status.upper()}: {file_count} files scanned, {crit} critical, {high} high, {med} medium.",
    }


def run_security_scan(
    cwd: Optional[str] = None,
    include_tier1: bool = True,
    data_dir: Optional[Path] = None,
    record_receipt: bool = True,
) -> Dict[str, Any]:
    """Run Tier 0 OWASP 2025/ASVS/Agentic + optional Tier 1 security scan."""
    repo = resolve_repo_root(cwd)
    files = iter_source_files(repo, SCAN_EXTS)
    findings = scan_dependencies(repo)
    for fpath in files:
        findings.extend(_scan_single_file(fpath, str(fpath.relative_to(repo))))

    tier1_used: List[str] = []
    if include_tier1:
        tier1_used, t1 = run_tier1_security_scanners(repo, files)
        findings.extend(t1)

    result = _build_security_result(repo, len(files), tier1_used, findings)
    if record_receipt:
        result["receipt_digest"] = StateDB(data_dir).record_receipt(repo, "security", result["status"], result["summary"], result)["digest"]
    return result
