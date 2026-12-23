"""Keep one project's acceptance records consistent across independent profiles."""
from __future__ import annotations

import errno
import json
import math
import os
import re
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator, Optional

from ..common import atomic_write_text, git_head_sha, run_proc, sha256_text


class LedgerError(ValueError):
    """The current run cannot be safely read or changed."""


BUSY = "UAT ledger busy. Retry after the other writer finishes."


@contextmanager
def _windows_lock(repo: Path, timeout: float) -> Iterator[None]:
    """Use a kernel mutex so even a read-only checkout needs no lock file."""
    if sys.platform != "win32":
        raise OSError("Windows mutexes require Windows")
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    name = "Global\\Anvil-UAT-" + sha256_text(os.path.normcase(str(repo.resolve())))
    handle = kernel.CreateMutexW(None, False, name)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        result = kernel.WaitForSingleObject(handle, int(timeout * 1000))
        if result == 0x102:  # WAIT_TIMEOUT
            raise LedgerError(BUSY)
        if result not in (0, 0x80):  # WAIT_OBJECT_0 or WAIT_ABANDONED
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            yield
        finally:
            kernel.ReleaseMutex(handle)
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def ledger_lock(repo: Path, timeout: float = 5.0) -> Iterator[None]:
    """Lock the stable checkout, never the ledger inode replaced on every save."""
    if sys.platform == "win32":
        with _windows_lock(repo, timeout):
            yield
        return
    import fcntl

    fd = os.open(repo, os.O_RDONLY)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LedgerError(BUSY)
                time.sleep(0.02)
        yield
    finally:
        os.close(fd)


def _strings(values: Any) -> bool:
    return isinstance(values, list) and all(isinstance(v, str) for v in values)


def _timestamp(value: Any) -> bool:
    return type(value) in (int, float) and 0 <= value and math.isfinite(value)


def _check_record(row: dict, key: str) -> None:
    if not isinstance(row, dict) or not isinstance(row.get(key), str) or not row[key].strip():
        raise ValueError("Missing or blank check ID")
    if not isinstance(row.get("head_sha"), str) or not _timestamp(row.get("recorded_at")):
        raise ValueError("Invalid record revision or timestamp")


def _validate_check(row: dict) -> None:
    _check_record(row, "id")
    for key in ("evidence_path", "evidence_sha256", "summary", "journey"):
        if not isinstance(row.get(key), str):
            raise ValueError(f"Invalid check field {key}")
    if not row["evidence_path"].strip() or not re.fullmatch("[0-9a-f]{64}", row["evidence_sha256"]):
        raise ValueError("Invalid evidence path or digest")
    if row.get("outcome") not in ("PASS", "FAIL", "BLOCKED") or not _strings(row.get("req_ids")):
        raise ValueError("Invalid check outcome or requirement IDs")


def _validate_metadata(ledger: dict) -> None:
    if not isinstance(ledger, dict) or ledger.get("schema") != "anvil.uat.v1":
        raise ValueError("Unrecognized schema")
    for key in ("title", "head_sha"):
        if not isinstance(ledger.get(key), str):
            raise ValueError(f"Invalid {key}")
    if not _strings(ledger.get("journeys")):
        raise ValueError("Invalid journeys")
    for key in ("last_fix_at", "created_at"):
        if not _timestamp(ledger.get(key)):
            raise ValueError(f"Invalid {key}")


def _validate(ledger: dict) -> None:
    _validate_metadata(ledger)
    for key in ("checks", "fixes"):
        if not isinstance(ledger.get(key), list):
            raise ValueError(f"Invalid {key}")
    for check in ledger["checks"]:
        _validate_check(check)
    for fix in ledger["fixes"]:
        _check_record(fix, "check_id")
        if not isinstance(fix.get("description"), str):
            raise ValueError("Invalid fix description")
    if ledger["last_fix_at"] != max((fix["recorded_at"] for fix in ledger["fixes"]), default=0):
        raise ValueError("Last fix timestamp disagrees with the recorded fixes")


def load_ledger(repo: Path) -> dict:
    path = repo / "uat/ledger.json"
    try:
        if path.is_symlink():
            raise ValueError("Expected a regular file")
        ledger = json.loads(path.read_text(encoding="utf-8"))
        _validate(ledger)
        return ledger
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError, OverflowError) as exc:
        raise LedgerError(f"Cannot read UAT ledger ({exc}). Repair or restore uat/ledger.json before retrying.") from exc


def _staging_dirs(repo: Path) -> Iterator[Path]:
    code, location, _ = run_proc(["git", "rev-parse", "--absolute-git-dir"], cwd=repo, timeout=5)
    if code or not location.strip():
        return
    metadata = Path(location.rstrip("\r\n"))
    if metadata == repo / ".git" or (metadata != repo and repo not in metadata.parents):
        yield metadata
    try:
        scratch = Path(tempfile.gettempdir()).resolve()
    except OSError:
        return
    if scratch != repo and repo not in scratch.parents:
        yield scratch


def write_record(path: Path, content: str) -> None:
    """Keep interrupted writes out of Git status when same-volume staging is available."""
    for folder in _staging_dirs(path.parent.parent):
        try:
            atomic_write_text(path, content, temp_dir=folder)
            return
        except OSError as exc:
            # Linked worktrees can have separate or read-only Git metadata.
            if exc.errno not in (errno.EXDEV, errno.EROFS, errno.EACCES, errno.EPERM):
                raise
    atomic_write_text(path, content)


def save_ledger(repo: Path, ledger: dict) -> None:
    _validate(ledger)
    write_record(repo / "uat/ledger.json", json.dumps(ledger, indent=2, sort_keys=True) + "\n")


def init_uat(repo: Path, title: Optional[str], journeys: Optional[list]) -> dict:
    path = repo / "uat/ledger.json"
    ledger = load_ledger(repo)
    metadata = {"title": title or repo.name, "journeys": journeys or ["core-end-to-end"]}
    if ledger:
        for key, value in (("title", title), ("journeys", journeys)):
            if value is not None and metadata[key] != ledger[key]:
                raise LedgerError(f"UAT ledger already has different {key}. Omit the option to resume this run.")
    else:
        if path.with_name("UAT-LOG.md").exists():
            raise LedgerError("Found UAT-LOG.md without a ledger. Restore uat/ledger.json or archive the log first.")
        (path.parent / "evidence").mkdir(parents=True, exist_ok=True)
        ledger = {
            "schema": "anvil.uat.v1", **metadata,
            "head_sha": git_head_sha(repo), "created_at": time.time(), "last_fix_at": 0.0,
            "checks": [], "fixes": [],
        }
        save_ledger(repo, ledger)
    return {"status": "ok", "ledger_path": str(path), "head_sha": ledger["head_sha"]}


def save_capture(repo: Path, kind: str, name: str, suffix: str, content: str) -> Path:
    folder = repo / "uat/evidence"
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48] or "item"
    with tempfile.NamedTemporaryFile(
        prefix=f"{kind}-{slug}-", suffix=suffix, dir=str(folder),
        mode="w", encoding="utf-8", newline="\n", delete=False,
    ) as file:
        file.write(content)
    return Path(file.name)
