"""OWASP 2025/ASVS/Agentic static security scanner + Tier 1 auto-merge adapters."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import detect_secrets, git_head_sha, iter_source_files, resolve_repo_root
from ..state_db import StateDB
from .edit_guard import _is_anvil_detector_file
from .security_ast import (
    TEXT_SINK_EXTS,
    scan_agentic_surface,
    scan_dependencies,
    scan_python_ast,
    scan_text_sinks,
)
from .tier1_adapters import run_tier1_security_scanners

SCAN_EXTS = (
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rs",
    ".sh", ".yml", ".yaml", ".json", ".toml", ".md", ".env",
)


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
    if fpath.suffix in TEXT_SINK_EXTS and not rel.startswith("tests/"):
        if not _is_anvil_detector_file(str(fpath), ("security.py", "security_ast.py", "shell_guard.py")):
            findings.extend(scan_text_sinks(rel, text))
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
