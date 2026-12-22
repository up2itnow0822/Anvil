"""Bind built-in acceptance captures to a stable Git product revision."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Dict, Optional, Set

from ..common import git_head_sha, run_proc

RECORDS = {"uat/ledger.json", "uat/UAT-LOG.md", "GOAL.md", "WORKFLOW.md", "CHANGELOG.md"}


def product_head(repo: Path) -> str:
    head = git_head_sha(repo)
    if head == "NO_GIT_HEAD":
        return head
    code, out, _ = run_proc(
        ["git", "status", "--porcelain=v1", "--no-renames", "--untracked-files=all", "-z"], cwd=repo, timeout=5,
    )
    paths = (line[3:] for line in out.split("\0") if line)
    if code or any(p not in RECORDS and not p.startswith("uat/evidence/") for p in paths):
        return "UNCOMMITTED"
    return head


def capture_revision(repo: Path, before: str) -> str:
    return before if product_head(repo) == before else "UNCOMMITTED"


def stamped_revision(path: Path) -> Optional[str]:
    """Recognize CLI and HTTP captures by content. Browser artifacts can be binary."""
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024)
    if raw.startswith(b"COMMAND: "):
        header = raw.partition(b"\n--- STDOUT ---")[0]
        match = re.search(rb"\nHEAD_SHA: ([^\n]+)$", header)
        return match[1].decode("ascii", "replace") if match else "UNKNOWN"
    if raw.startswith(b"{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            return None
        if isinstance(obj, dict) and "http_status" in obj and "head_sha" in obj:
            return str(obj["head_sha"])
    return None


def _evidence_paths(ledger: dict) -> Set[str]:
    latest = {c["id"]: c for c in ledger.get("checks", [])}
    evidence = (c["evidence_path"].replace("\\", "/") for c in latest.values())
    return {path for path in evidence if path.startswith("uat/evidence/")}


def _failed_artifacts(repo: Path, revision: str) -> Set[str]:
    code, text, _ = run_proc(["git", "cat-file", "blob", f"{revision}:uat/ledger.json"], cwd=repo, timeout=5)
    if code:
        return set()
    try:
        return _evidence_paths(json.loads(text))
    except (ValueError, TypeError, AttributeError, KeyError):
        return set()


def same_product_revision(
    repo: Path, tested: str, head: str, ledger: Optional[Dict[str, Any]] = None, *, failed: bool = False,
) -> bool:
    """Allow release records and checked artifacts, never an arbitrary uat/ subtree."""
    if tested == head:
        return True
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", tested):
        return False
    code, paths, _ = run_proc(
        ["git", "diff", "--name-only", "--no-renames", "-z", tested, head, "--"], cwd=repo, timeout=5,
    )
    changed = set(paths.split("\0")) - RECORDS - _evidence_paths(ledger or {}) - {""}
    # A later failure may add its own tracked captures. Only widen the veto, never a pass.
    if failed and changed and all(p.startswith("uat/evidence/") for p in changed):
        changed -= _failed_artifacts(repo, tested)
    return code == 0 and not changed
