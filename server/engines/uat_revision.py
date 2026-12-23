"""Bind built-in acceptance captures to a stable Git product revision."""
from __future__ import annotations

import hashlib
import json
import os
import posixpath
import re
import subprocess
import time
import unicodedata
from pathlib import Path
from typing import Any, Dict, Optional, Set, Tuple

from ..common import git_head_sha, run_proc
from .committed_source import read_git
from .uat_storage import ledger_lock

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


def start_capture(repo: Path) -> Tuple[str, float]:
    # Only take the lock around snapshots. Never hold it across user code or I/O.
    with ledger_lock(repo):
        return product_head(repo), time.time()


def capture_revision(repo: Path, before: str) -> str:
    with ledger_lock(repo):
        return before if product_head(repo) == before else "UNCOMMITTED"


def capture_stamp(path: Path) -> Tuple[Optional[str], Optional[float]]:
    """Older captures have a revision alone. Browser artifacts can be binary."""
    with path.open("rb") as stream:
        raw = stream.read(1024 * 1024)
    if raw.startswith(b"COMMAND: "):
        header = raw.partition(b"\n--- STDOUT ---")[0]
        match = re.search(rb"\n(?:STARTED_AT: ([0-9.]+)\n)?HEAD_SHA: ([^\n]+)$", header)
        if not match:
            return "UNKNOWN", None
        return match[2].decode("ascii", "replace"), float(match[1]) if match[1] else None
    if raw.startswith(b"{"):
        try:
            obj = json.loads(raw)
        except ValueError:
            return None, None
        if isinstance(obj, dict) and "http_status" in obj and "head_sha" in obj:
            started = obj.get("started_at")
            return str(obj["head_sha"]), started if type(started) in (int, float) else None
    return None, None


def _alias_key(path: str) -> str:
    return unicodedata.normalize("NFC", path).casefold()


def _same_entry(repo: Path, left: str, right: str) -> bool:
    try:
        return os.path.samestat((repo / left).lstat(), (repo / right).lstat())
    except (OSError, ValueError):
        return False


def recorded_path(repo: Path, path: str) -> str:
    """Retain the actual directory entry so a case-sensitive checkout can reopen it."""
    normalized = posixpath.normpath(path)
    if not normalized.startswith("uat/") or not _same_entry(repo, path, normalized):
        return path
    folder = repo
    for part in normalized.split("/"):
        try:
            names = os.listdir(folder)
        except OSError:
            return normalized
        if part not in names:
            part = next((n for n in names if _alias_key(n) == _alias_key(part)
                         and _same_entry(folder, n, part)), part)
        folder = folder / part
    return folder.relative_to(repo).as_posix()


def _matching_name(repo: Path, raw: str, candidates: list) -> Optional[str]:
    path = posixpath.normpath(raw)
    if path in candidates:
        if ".." not in raw.split("/") or _same_entry(repo, raw, path):
            return path
    elif len(candidates) == 1 and _same_entry(repo, raw, candidates[0]):
        # Distinct hard links may have the same inode. Check their directory entries too.
        if recorded_path(repo, raw) == recorded_path(repo, candidates[0]):
            return candidates[0]
    return None


def _evidence_hashes(repo: Path, ledger: dict, changed: Set[str]) -> Dict[str, str]:
    """If a file was reused, its last recorded contents are authoritative."""
    aliases: Dict[str, list] = {}
    for name in changed:
        if name.startswith("uat/evidence/"):
            aliases.setdefault(_alias_key(name), []).append(name)
    hashes = {}
    for check in ledger.get("checks", []):
        raw = check["evidence_path"].replace("\\", "/")
        candidates = aliases.get(_alias_key(posixpath.normpath(raw)), [])
        path = _matching_name(repo, raw, candidates)
        if path:
            hashes[path] = check["evidence_sha256"]
    return hashes


def _matching_artifacts(repo: Path, head: str, changed: Set[str], ledger: dict) -> bool:
    """Only exclude regular files matching the recorded bytes in the candidate commit."""
    hashes = _evidence_hashes(repo, ledger, changed)
    if not changed <= hashes.keys():
        return False
    try:
        listing = read_git(repo, "ls-tree", "-rz", head, "--", "uat/evidence/")
        entries = {}
        for item in listing.split(b"\0"):
            if item:
                header, name = item.split(b"\t", 1)
                mode, _, oid = header.decode("ascii").split()
                if mode in ("100644", "100755"):
                    entries[name.decode("utf-8")] = oid
        for path in changed:
            if path not in entries:
                return False
            content = read_git(repo, "cat-file", "blob", entries[path])
            if hashlib.sha256(content).hexdigest() != hashes[path]:
                return False
        return True
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _failed_artifacts(repo: Path, revision: str, changed: Set[str]) -> Set[str]:
    code, text, _ = run_proc(["git", "cat-file", "blob", f"{revision}:uat/ledger.json"], cwd=repo, timeout=5)
    if code:
        return set()
    try:
        return set(_evidence_hashes(repo, json.loads(text), changed))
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
    changed = set(paths.split("\0")) - RECORDS - {""}
    # A later failure may add its own tracked captures. Only widen the veto, never a pass.
    if failed and changed and all(p.startswith("uat/evidence/") for p in changed):
        changed -= _failed_artifacts(repo, tested, changed) | set(_evidence_hashes(repo, ledger or {}, changed))
    return code == 0 and (not changed or _matching_artifacts(repo, head, changed, ledger or {}))
