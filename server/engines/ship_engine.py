"""Release engineering engine: preflight, semver sync, changelog, clean-room smoke, rollback check."""
from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import IGNORE_DIRS, git_branch, git_head_sha, resolve_repo_root, run_proc
from ..state_db import StateDB
from .review_scope import review_scope
from .uat_ledger import latest_product_receipt
from .version_sync import sync_versions as _sync_versions


def _version_check(result: dict) -> Dict[str, Any]:
    detail = "No static release versions declared"
    if result.get("error"):
        detail = result["error"]
    elif result["versions"]:
        label = "Synced" if result["in_sync"] else "Mismatched"
        detail = f"{label} versions: {result['versions']}"
    return {"name": "semver_sync", "pass": result["in_sync"], "detail": detail}


def _classify_commit_line(line: str) -> str:
    low = line.lower()
    if any(k in low for k in ("fix", "bug", "patch", "security")):
        return "Fixed"
    if any(k in low for k in ("feat", "add", "new", "init")):
        return "Added"
    return "Changed"


def _build_changelog(repo: Path, since_ref: Optional[str] = None) -> Dict[str, Any]:
    ref = since_ref
    if not ref:
        code, tag_out, _ = run_proc(["git", "describe", "--tags", "--abbrev=0"], cwd=repo, timeout=5)
        ref = tag_out.strip() if code == 0 and tag_out.strip() else None
    cmd = ["git", "log", "--pretty=format:%h %s", "-n", "40"] + ([f"{ref}..HEAD"] if ref else [])
    code, out, _ = run_proc(cmd, cwd=repo, timeout=8)
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()] if code == 0 else []
    buckets: Dict[str, List[str]] = {"Added": [], "Fixed": [], "Changed": []}
    for ln in lines:
        buckets[_classify_commit_line(ln)].append(f"- {ln}")
    md_parts = [f"## Unreleased ({time.strftime('%Y-%m-%d')})"]
    for heading, items in buckets.items():
        if items:
            md_parts.extend([f"\n### {heading}"] + items)
    return {"status": "ok", "since": ref or "initial", "commit_count": len(lines), "markdown": "\n".join(md_parts)}


def _default_smoke_cmd(dest: Path) -> Optional[List[str]]:
    if (dest / "scripts" / "install.sh").is_file():
        return ["/bin/sh", "scripts/install.sh", "--install", "--doctor", "--target", "antigravity"]
    if (dest / "pyproject.toml").is_file() or (dest / "tests").is_dir():
        return ["python3", "-m", "unittest", "discover", "-s", "tests"]
    if (dest / "package.json").is_file():
        return ["npm", "test"]
    return None


def _clean_room_smoke(repo: Path, smoke_command: Optional[List[str]] = None, timeout: int = 45) -> Dict[str, Any]:
    staging = Path(tempfile.mkdtemp(prefix="anvil-cleanroom-"))
    try:
        dest, iso_home = staging / "app", staging / "home"
        iso_home.mkdir(parents=True, exist_ok=True)
        shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*IGNORE_DIRS, ".git", "uat"), symlinks=False)
        cmd = smoke_command or _default_smoke_cmd(dest)
        if not cmd:
            return {"status": "fail", "error": "No default smoke command detected; pass smoke_command explicitly."}
        clean_env = {"HOME": str(iso_home), "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "TERM": "dumb", "ANVIL_DATA_DIR": str(staging / "data")}
        t0 = time.monotonic()
        code, out, err = run_proc(cmd, cwd=dest, timeout=timeout, env=clean_env)
        return {"status": "pass" if code == 0 else "fail", "command": cmd, "exit_code": code, "duration_ms": int((time.monotonic() - t0) * 1000), "stdout_tail": out[-1200:], "stderr_tail": err[-800:]}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _latest_valid_uat_receipt(repo: Path, db: StateDB, head: str) -> Optional[Dict[str, Any]]:
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT status, digest, head_sha, payload_json FROM receipts "
            "WHERE repo_root = ? AND stage = 'uat' ORDER BY created_at DESC, id DESC",
            (str(repo),),
        )
        return latest_product_receipt(repo, head, rows)


def _git_check(repo: Path, head: str, require_clean: bool) -> Dict[str, Any]:
    code, out, _ = run_proc(["git", "status", "--porcelain", "--no-renames", "-z"], cwd=repo, timeout=5)
    if head == "NO_GIT_HEAD" or code != 0:
        return {"name": "git_clean", "pass": False, "detail": "A Git commit and readable working tree are required."}
    dirty = [line[3:] for line in out.split("\0") if line]
    detail = f"{len(dirty)} uncommitted path(s): {', '.join(dirty[:5])}" if dirty else "Clean working tree"
    return {"name": "git_clean", "pass": not dirty or not require_clean, "detail": detail}


def _receipt_check(stage: str, receipts: Dict[str, Any], head: str) -> Dict[str, Any]:
    rec = receipts.get(stage)
    ok = bool(rec and (rec["status"] == "pass" or (stage != "uat" and rec["status"] == "warn")))
    detail = f"{rec['status'].upper()} ({rec['digest'][:10]})" if rec else f"Missing fresh receipt for HEAD {head[:10]}"
    return {"name": f"head_receipt_{stage}", "pass": ok, "detail": detail}


def _preflight(repo: Path, data_dir: Optional[Path], require_clean_git: bool = True) -> Dict[str, Any]:
    head = git_head_sha(repo)
    db = StateDB(data_dir)
    receipts = db.latest_receipts(repo, head)["receipts"]
    receipts["uat"] = _latest_valid_uat_receipt(repo, db, head)
    versions = _sync_versions(repo)
    has_docs = all(((repo / "README.md").is_file(), (repo / "LICENSE").is_file() or (repo / "LICENSE.md").is_file(), (repo / "CHANGELOG.md").is_file()))
    checks = [
        _git_check(repo, head, require_clean_git),
        _version_check(versions),
        _receipt_check("quality", receipts, head),
        _receipt_check("security", receipts, head),
        _receipt_check("uat", receipts, head),
        {"name": "release_docs", "pass": has_docs, "detail": f"README+LICENSE+CHANGELOG present={has_docs}"},
    ]
    status = "pass" if all(c["pass"] for c in checks) else "fail"
    summary = (f"Ship preflight {status.upper()}: {sum(1 for c in checks if c['pass'])}/{len(checks)} "
               f"local gates passed on HEAD {head[:10]}. Independent clearance was not evaluated.")
    payload = {
        "status": status, "head_sha": head, "branch": git_branch(repo), "versions": versions["versions"],
        "checks": checks, "external_clearance": "not_evaluated", "summary": summary,
    }
    payload["receipt_digest"] = db.record_receipt(repo, "ship", status, summary, payload, head_sha=head)["digest"]
    return payload


def run_ship_tool(
    action: str,
    cwd: Optional[str] = None,
    data_dir: Optional[Path] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    repo = resolve_repo_root(cwd)
    act = (action or "preflight").strip().lower()
    if kwargs.get("export_source") and act != "review_scope":
        return {"status": "error", "error": "export_source requires the review_scope action."}
    dispatch = {
        "review_scope": lambda: review_scope(repo, data_dir, kwargs.get("export_source", False)),
        "preflight": lambda: _preflight(repo, data_dir, require_clean_git=bool(kwargs.get("require_clean_git", True))),
        "version_sync": lambda: _sync_versions(repo, kwargs.get("version")),
        "changelog": lambda: _build_changelog(repo, kwargs.get("since")),
        "clean_room_smoke": lambda: _clean_room_smoke(repo, [str(c) for c in kwargs["smoke_command"]] if kwargs.get("smoke_command") else None, int(kwargs.get("timeout", 45))),
    }
    fn = dispatch.get(act)
    return fn() if fn else {"status": "error", "error": f"Unknown ship action: {action}"}
