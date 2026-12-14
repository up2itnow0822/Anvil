"""Diff-ratcheted code quality orchestrator + Tier 1 linter merger."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..common import git_head_sha, iter_source_files, load_config, resolve_repo_root, run_proc
from ..state_db import StateDB
from .edit_guard import _is_anvil_detector_file, count_mock_hits
from .quality_ast import (
    analyze_brace_text,
    analyze_python_text,
    check_dox_drift,
    detect_clones,
    detect_import_cycles,
)
from .tier1_adapters import run_tier1_quality_linters

QUALITY_EXTS = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".go", ".rs")


def _parse_diff_status(out: str, changed: Set[str], created: Set[str]) -> None:
    # --no-renames gives a fixed pair of NUL-terminated fields per change.
    fields = iter(out.split("\0"))
    for status, rel in zip(fields, fields):
        changed.add(rel)
        if status == "A":
            created.add(rel)


def _parse_porcelain_status(out: str, changed: Set[str], created: Set[str]) -> None:
    for line in out.split("\0"):
        if len(line) < 4:
            continue
        rel = line[3:]
        changed.add(rel)
        if line[:2] == "??" or line[0] == "A":
            created.add(rel)


def _git_changed_info(repo: Path, base_ref: Optional[str] = None) -> Tuple[Set[str], Set[str]]:
    changed: Set[str] = set()
    created: Set[str] = set()
    if base_ref:
        code, out, _ = run_proc(["git", "diff", "--name-status", "-z", "--no-renames", f"{base_ref}...HEAD", "--"], cwd=repo, timeout=8)
        if code == 0:
            _parse_diff_status(out, changed, created)
    code, out, _ = run_proc(["git", "status", "--porcelain=v1", "-z", "--no-renames", "--untracked-files=all"], cwd=repo, timeout=8)
    if code == 0:
        _parse_porcelain_status(out, changed, created)
    return changed, created


def _git_old_file(repo: Path, rel: str, base_ref: Optional[str] = None) -> str:
    code, out, _ = run_proc(["git", "show", f"{base_ref or 'HEAD'}:{rel}"], cwd=repo, timeout=5)
    return out if code == 0 else ""


def _check_file_loc_and_mocks(
    fpath: Path,
    rel: str,
    text: str,
    old_text: str,
    is_new: bool,
    cfg: Dict[str, Any],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    blocking: List[Dict[str, Any]] = []
    debt: List[Dict[str, Any]] = []
    loc = len(text.splitlines())
    old_loc = len(old_text.splitlines()) if old_text else 0
    max_loc = cfg["quality"]["maxNewFileLoc"]
    if loc > max_loc:
        issue = {"rule": "file-loc", "severity": "medium", "file": rel, "line": 1, "message": f"File is {loc} LOC (budget <= {max_loc}).", "remediation": "Split cohesive submodules."}
        (blocking if (is_new or loc > old_loc + 20) else debt).append(issue)
    if not cfg.get("allowMocks", False) and not _is_anvil_detector_file(str(fpath), ("edit_guard.py", "quality.py", "quality_ast.py")):
        new_m, old_m = count_mock_hits(text), count_mock_hits(old_text)
        net_m = [k for k, v in new_m.items() if v > old_m.get(k, 0)]
        if net_m:
            blocking.append({"rule": "net-new-mocks", "severity": "high", "file": rel, "line": 1, "message": f"Net-new mock constructs: {', '.join(net_m)}.", "remediation": "Test against real implementations."})
    return blocking, debt


def _partition_python_issues(
    issues: List[Dict[str, Any]],
    fn_stats: Dict[str, Tuple[int, int, int, int]],
    old_fn_stats: Dict[str, Tuple[int, int, int, int]],
    is_new: bool,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    blocking: List[Dict[str, Any]] = []
    debt: List[Dict[str, Any]] = []
    for iss in issues:
        sym = iss.get("symbol")
        if iss["severity"] == "high" or is_new or not sym or sym not in old_fn_stats:
            blocking.append(iss)
            continue
        cur, prev = fn_stats.get(sym, (0, 0, 0, 0)), old_fn_stats[sym]
        worsened = cur[0] > prev[0] or cur[1] > prev[1] or cur[2] > prev[2]
        (blocking if worsened else debt).append(iss)
    return blocking, debt


def _evaluate_file(
    repo: Path,
    fpath: Path,
    is_new: bool,
    base_ref: Optional[str],
    cfg: Dict[str, Any],
) -> Tuple[Optional[Tuple[str, str]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    rel = str(fpath.relative_to(repo))
    try:
        text = fpath.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None, [], []
    old_text = "" if is_new else _git_old_file(repo, rel, base_ref)
    blocking, debt = _check_file_loc_and_mocks(fpath, rel, text, old_text, is_new, cfg)
    limits = cfg["quality"]
    if fpath.suffix == ".py":
        issues, fn_stats = analyze_python_text(text, rel, limits)
        _, old_fn_stats = analyze_python_text(old_text, rel, limits) if old_text else ([], {})
        pb, pd = _partition_python_issues(issues, fn_stats, old_fn_stats, is_new)
        blocking.extend(pb)
        debt.extend(pd)
    else:
        for iss in analyze_brace_text(text, rel, limits):
            (blocking if (iss["severity"] == "high" or is_new) else debt).append(iss)
    return (rel, text), blocking, debt


def _build_quality_result(
    repo: Path,
    effective_scope: str,
    target_count: int,
    tier1_used: List[str],
    blocking: List[Dict[str, Any]],
    legacy_debt: List[Dict[str, Any]],
) -> Dict[str, Any]:
    high_count = sum(1 for i in blocking if i["severity"] == "high")
    med_count = sum(1 for i in blocking if i["severity"] == "medium")
    status = "fail" if high_count > 0 else ("warn" if med_count > 0 else "pass")
    return {
        "status": status, "scope": effective_scope, "head_sha": git_head_sha(repo),
        "files_scanned": target_count, "tier1_tools_merged": tier1_used,
        "counts": {"blocking_high": high_count, "blocking_medium": med_count, "blocking_total": len(blocking), "legacy_debt_queued": len(legacy_debt)},
        "findings": blocking, "legacy_debt": legacy_debt,
        "summary": f"Quality {status.upper()} ({effective_scope}): {target_count} files scanned, {high_count} high, {med_count} medium, {len(legacy_debt)} legacy debt.",
    }


def run_quality_check(
    cwd: Optional[str] = None,
    scope: str = "diff",
    base_ref: Optional[str] = None,
    data_dir: Optional[Path] = None,
    record_receipt: bool = True,
) -> Dict[str, Any]:
    """Run Boy-Scout diff-ratcheted (or full) deterministic quality gate."""
    repo = resolve_repo_root(cwd)
    cfg = load_config(repo)
    all_files = iter_source_files(repo, QUALITY_EXTS)
    changed_set, created_set = _git_changed_info(repo, base_ref)
    use_diff = scope == "diff" and bool(changed_set)
    target_files = [f for f in all_files if f.relative_to(repo).as_posix() in changed_set] if use_diff else all_files

    blocking: List[Dict[str, Any]] = []
    legacy_debt: List[Dict[str, Any]] = []
    file_texts: List[Tuple[str, str]] = []
    for fpath in target_files:
        ft, f_block, f_debt = _evaluate_file(repo, fpath, (not use_diff) or (fpath.relative_to(repo).as_posix() in created_set), base_ref, cfg)
        if ft:
            file_texts.append(ft)
        blocking.extend(f_block)
        legacy_debt.extend(f_debt)

    blocking.extend(detect_import_cycles(repo, all_files))
    blocking.extend(detect_clones(file_texts, int(cfg["quality"].get("minCloneLines", 8))))
    tier1_used, tier1_findings = run_tier1_quality_linters(repo, target_files)
    blocking.extend(tier1_findings)
    legacy_debt.extend(check_dox_drift(repo))

    result = _build_quality_result(repo, "diff" if use_diff else "full", len(target_files), tier1_used, blocking, legacy_debt)
    if record_receipt:
        result["receipt_digest"] = StateDB(data_dir).record_receipt(repo, "quality", result["status"], result["summary"], result)["digest"]
    return result
