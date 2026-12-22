"""Describe a committed source tree and optionally verify a private, history-free ZIP."""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile
import unicodedata
import zipfile
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional, Tuple

from ..common import resolve_data_dir, sha256_file

Entries = Dict[str, Tuple[str, str]]
GIT = ["git", "--no-replace-objects"]


def _git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        [*GIT, *args], cwd=repo, capture_output=True, timeout=30, check=True,
    ).stdout


def _clean_head(repo: Path) -> str:
    head = _git(repo, "rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")
    if _git(repo, "status", "--porcelain=v1", "-z", "--untracked-files=normal", "--ignore-submodules=none"):
        raise ValueError("Review scope requires a clean Git working tree. Commit the candidate first.")
    return head


def _entries(repo: Path, tree: str) -> Entries:
    raw = _git(repo, "ls-tree", "-rz", "--full-tree", tree)
    entries = {}
    for record in raw.split(b"\0"):
        if record:
            header, name = record.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split()
            entries[name.decode("utf-8")] = mode, oid
    return entries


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
    # Match Git's object framing, including in SHA-1 repositories. The ZIP itself uses SHA-256.
    digest = hashlib.new(algorithm, usedforsecurity=False)
    digest.update(f"blob {item.file_size}\0".encode("ascii"))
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


def _check_names(entries: Entries) -> None:
    seen = {}
    for name in entries:
        if "\\" in name:
            raise ValueError("Cannot export ambiguous paths containing backslashes.")
        path = PurePosixPath(name)
        for component in (path, *path.parents):
            key = unicodedata.normalize("NFC", str(component)).casefold()
            identity = (component, component == path)
            if seen.setdefault(key, identity) != identity:
                raise ValueError("Cannot export ambiguous file or directory names after case and Unicode folding.")


def _check_exportable(entries: Entries) -> None:
    if any(mode not in ("100644", "100755") for mode, _ in entries.values()):
        raise ValueError("Source export requires regular files. Review symlinks and gitlinks separately.")
    if not entries:
        raise ValueError("Cannot export an empty source tree.")
    _check_names(entries)


def _export(repo: Path, data: Path, entries: Entries, head: str, algorithm: str) -> Dict[str, Any]:
    _check_exportable(entries)
    directory = (data / "reviews").resolve()
    if directory == repo or repo in directory.parents:
        raise ValueError("Select a data directory outside the repository for source export.")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=f"source-{head[:12]}-", suffix=".zip", dir=directory)
    path = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            subprocess.run([*GIT, "-c", "core.autocrlf=false", "archive", "--format=zip", head], cwd=repo, stdout=out,
                           stderr=subprocess.PIPE, check=True, timeout=120)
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
        tree = _git(repo, "rev-parse", "--verify", head + "^{tree}").strip().decode("ascii")
        if len(head) not in (40, 64) or len(tree) != len(head):
            raise ValueError("Expected SHA-1 or SHA-256 Git objects.")
        algorithm = "sha1" if len(head) == 40 else "sha256"
        entries = _entries(repo, tree)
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
