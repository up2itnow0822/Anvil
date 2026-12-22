"""Describe a committed source tree and optionally verify a private, history-free ZIP."""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional

from ..common import resolve_data_dir, sha256_file
from .committed_source import (
    DIRECTORY_MODE,
    GIT,
    Entries,
    blob_hasher,
    check_regular_tree,
    committed_head,
    git_environment,
    read_git,
    tree_entries,
    tree_identity,
)


def _clean_head(repo: Path) -> str:
    head = committed_head(repo)
    if read_git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=normal", "--ignore-submodules=none"):
        raise ValueError("Review scope requires a clean Git working tree. Commit the candidate first.")
    return head


def _inventory(entries: Entries) -> Dict[str, Any]:
    """Count paths, never imply which languages or files have been reviewed."""
    suffixes: Counter[str] = Counter()
    modes: Counter[str] = Counter()
    for name, (mode, _) in entries.items():
        modes[mode] += 1
        suffix = PurePosixPath(name).suffix.lower()
        if re.fullmatch(r"\.[a-z0-9_+-]{1,16}", suffix):
            suffixes[suffix] += 1
    shown = dict(suffixes.most_common(32))
    return {
        "tracked_entries": len(entries), "extensions": shown,
        "other_entries": len(entries) - sum(shown.values()),
        "symlinks": modes["120000"], "gitlinks": modes["160000"],
    }


def _blob_id(source: zipfile.ZipFile, item: zipfile.ZipInfo, algorithm: str) -> str:
    digest = blob_hasher(item.file_size, algorithm)
    with source.open(item) as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _verify(path: Path, entries: Entries, head: str, algorithm: str) -> None:
    """Git archive can omit or rewrite tracked files using export-ignore or export-subst."""
    with zipfile.ZipFile(path) as source:
        if source.comment != head.encode("ascii"):
            raise ValueError("The archive does not identify the requested commit.")
        pending = entries.copy()
        for item in source.infolist():
            if item.is_dir():
                continue
            mode, oid = pending.pop(item.filename, ("", ""))
            executable = bool((item.external_attr >> 16) & 0o111)
            if executable != (mode == "100755") or oid != _blob_id(source, item, algorithm):
                raise ValueError("Archive differs from Git blobs. Check line endings, export-subst, filters and modes.")
        if pending:
            raise ValueError("Archive omits committed files. Check export-ignore attributes.")


def _export(repo: Path, data: Path, entries: Entries, head: str, algorithm: str) -> Dict[str, Any]:
    check_regular_tree(entries, "Source export")
    directory = (data / "reviews").resolve()
    if directory == repo or repo in directory.parents:
        raise ValueError("Select a data directory outside the repository for source export.")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"source-{head[:12]}-", suffix=".zip", dir=directory)
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            subprocess.run([*GIT, "-c", "core.autocrlf=false", "archive", "--format=zip", head], cwd=repo, stdout=out,
                           stderr=subprocess.PIPE, check=True, timeout=120, env=git_environment())
        _verify(path, entries, head, algorithm)
        result = {"path": str(path), "sha256": sha256_file(path), "bytes": path.stat().st_size}
        if _clean_head(repo) != head:
            raise ValueError("The candidate changed during export. Retry on a stable commit.")
        return result
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def review_scope(repo: Path, data_dir: Optional[Path], export_source: bool) -> Dict[str, Any]:
    try:
        head = _clean_head(repo)
        tree, algorithm = tree_identity(repo, head)
        entries = {name: entry for name, entry in tree_entries(repo, tree).items() if entry[0] != DIRECTORY_MODE}
        result = {
            "status": "ok", "head_sha": head, "tree_sha": tree, "object_format": algorithm,
            "external_clearance": "not_evaluated", **_inventory(entries),
            "summary": "Committed paths only. Check tracked material before sharing. No assessment performed.",
        }
        if export_source:
            result["archive"] = _export(repo, data_dir or resolve_data_dir(), entries, head, algorithm)
        elif _clean_head(repo) != head:
            raise ValueError("The candidate changed during inventory. Retry on a stable commit.")
        return result
    except subprocess.CalledProcessError:
        error = "Git could not read or export the candidate. Check HEAD, the working tree and local objects."
    except subprocess.TimeoutExpired:
        error = "Git timed out preparing the review scope."
    except UnicodeError:
        error = "Source review requires UTF-8 Git paths."
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        error = str(exc)
    return {"status": "error", "error": error, "external_clearance": "not_evaluated"}
