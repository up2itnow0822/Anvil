"""Store and page complete tool results within one Anvil data directory."""
from __future__ import annotations

import json
import os
import re
import secrets
import stat
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Iterator, Optional


MAX_RESPONSE_CHARS = 5800  # Pretty-printed tool JSON, before MCP framing.
RESULT_ID_PATTERN = r"^[0-9a-f]{32}$"
_UNAVAILABLE = "Result is unavailable in this Anvil data directory"
# Canonical ASCII JSON contains printable ASCII and LF. Each byte costs at most two
# characters as a chunk string. Reserve 256 characters for the page fields and offsets.
_CHUNK_BYTES = (MAX_RESPONSE_CHARS - 256) // 2
_INVALID_BYTES = re.compile(rb"[^\n -~]")
_BINARY = getattr(os, "O_BINARY", 0)
_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _is_reparse_point(info: os.stat_result) -> bool:
    return bool(getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


@contextmanager
def _spill_dir(data_dir: Path, create: bool = False) -> Iterator[tuple[Path, Optional[int]]]:
    directory = data_dir / "spills"
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    if os.open in os.supports_dir_fd and _NOFOLLOW:
        descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW)
        try:
            yield directory, descriptor
        finally:
            os.close(descriptor)
        return

    # Windows uses path operations. Refuse directory links and junctions and check
    # the same directory remains in place around the file operation.
    before = directory.lstat()
    if not stat.S_ISDIR(before.st_mode) or _is_reparse_point(before):
        raise ValueError(_UNAVAILABLE)
    yield directory, None
    after = directory.lstat()
    if _is_reparse_point(after) or not os.path.samestat(before, after):
        raise ValueError(_UNAVAILABLE)


def _store_result(data_dir: Path, serialized: str) -> tuple[str, Path]:
    """Write the canonical JSON once under a freshly reserved private name."""
    with _spill_dir(data_dir, create=True) as (directory, directory_fd):
        while True:
            result_id = secrets.token_hex(16)
            path = directory / f"result-{result_id}.json"
            entry = path.name if directory_fd is not None else path
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY | _NOFOLLOW
            try:
                descriptor = os.open(entry, flags, 0o600, dir_fd=directory_fd)
            except FileExistsError:
                continue
            break
        try:
            with os.fdopen(descriptor, "wb") as stream:
                stream.write(serialized.encode("ascii"))
        except BaseException:
            with suppress(OSError):
                os.unlink(entry, dir_fd=directory_fd)
            raise
    return result_id, path


def _fits(payload: dict, max_chars: int) -> bool:
    return len(json.dumps(payload, indent=2, default=str)) <= max_chars


def _fit_preview(preview: dict, key: str, max_chars: int) -> None:
    # JSON can encode a single character as two escaped UTF-16 code units.
    while preview[key] and not _fits(preview, max_chars):
        preview[key] = preview[key][:len(preview[key]) // 2]


def _feedback_preview(payload: dict, spill: dict, max_chars: int) -> dict:
    """Keep the cursor contiguous with what a remote caller can actually see."""
    rows = payload["items"]
    shown: list[dict] = []
    page = {"items": shown, "next_before_id": payload["next_before_id"],
            "items_truncated": len(rows), **spill}
    for row in rows:
        shown.append(row)
        page["next_before_id"] = row["id"]
        if not _fits(page, max_chars):
            shown.pop()
            break
    if not shown and rows:
        shown.append({"id": rows[0]["id"], "truncated": True})
    page["items_truncated"] = len(rows) - len(shown)
    page["next_before_id"] = shown[-1]["id"] if page["items_truncated"] else payload["next_before_id"]
    return page


def _result_summary(payload: dict, spill: dict, max_chars: int) -> dict:
    summary = {"status": payload.get("status", "ok"), "summary": "Output exceeded the response budget.", **spill}
    # A custom receipt's status can itself be larger than the entire preview.
    # Never shorten it into a misleading success or failure code.
    if summary["status"] not in ("ok", "pass", "warn", "fail", "error") and not _fits(summary, max_chars):
        summary.update(status="truncated", status_truncated=True)
    if "error" in payload:
        summary["error"] = str(payload["error"])[:1000]
        _fit_preview(summary, "error", max_chars)
    for key in ("counts", "head_sha", "tree_sha", "found", "open_feedback_count", "pending_handoff", "open_feedback"):
        if key not in payload:
            continue
        summary[key] = payload[key]
        if key == "open_feedback":
            summary[key] = [{"id": row["id"], "truncated": True} for row in payload[key]]
        if not _fits(summary, max_chars):
            del summary[key]
    return summary


def _changelog_preview(payload: dict, spill: dict, max_chars: int) -> dict:
    preview = {key: payload[key] for key in ("status", "commit_count", "since_sha", "head_sha") if key in payload}
    preview.update(markdown_preview=payload["markdown"][:1000], markdown_truncated=True, **spill)
    _fit_preview(preview, "markdown_preview", max_chars)
    return preview


def _preview_payload(payload: dict, spill: dict, max_chars: int) -> dict:
    if "next_before_id" in payload and "items" in payload:
        return _feedback_preview(payload, spill, max_chars)
    if "markdown" in payload and "commit_count" in payload:
        return _changelog_preview(payload, spill, max_chars)

    compact: dict[str, Any] = {}
    for key, val in payload.items():
        if isinstance(val, list) and len(val) > 12:
            compact[key] = val[:10]
            compact[f"{key}_truncated"] = len(val) - 10
        elif key != "status" and isinstance(val, str) and len(val) > 1200:
            compact[key] = val[:1100] + "... [truncated]"
        else:
            compact[key] = val
    compact.update(spill)
    return compact if _fits(compact, max_chars) else _result_summary(payload, spill, max_chars)


def compact_result(payload: dict, serialized: str, data_dir: Path, max_chars: int) -> dict:
    result_id, path = _store_result(data_dir, serialized)
    spill = {"result_id": result_id, "_spilled_full_output": str(path),
             "result_read": "Call anvil_state action=result_read with result_id. Join chunks, using next_offset as offset until null."}
    preview = _preview_payload(payload, spill, max_chars)
    if _fits(preview, max_chars):
        return preview
    # Extremely long serialized paths must leave room for the remotely usable ID.
    del spill["_spilled_full_output"]
    preview = _preview_payload(payload, spill, max_chars)
    return preview if _fits(preview, max_chars) else _result_summary(payload, spill, max_chars)


def _is_private_file(info: os.stat_result) -> bool:
    return (stat.S_ISREG(info.st_mode) and not _is_reparse_point(info) and info.st_nlink == 1
            and (os.name != "posix" or not info.st_mode & 0o077))


def _read_chunk(data_dir: Path, result_id: str, offset: int) -> tuple[str, int]:
    with _spill_dir(data_dir) as (directory, directory_fd):
        name = f"result-{result_id}.json"
        entry = name if directory_fd is not None else directory / name
        before = os.lstat(entry, dir_fd=directory_fd)
        if not _is_private_file(before):
            raise ValueError(_UNAVAILABLE)
        flags = os.O_RDONLY | _BINARY | _NOFOLLOW | getattr(os, "O_NONBLOCK", 0)
        descriptor = os.open(entry, flags, dir_fd=directory_fd)
        with os.fdopen(descriptor, "rb") as stream:
            opened = os.fstat(descriptor)
            if not _is_private_file(opened) or not os.path.samestat(before, opened):
                raise ValueError(_UNAVAILABLE)
            total = opened.st_size
            if offset > total:
                raise ValueError(f"offset exceeds result size ({total} bytes)")
            stream.seek(offset)
            requested = min(_CHUNK_BYTES, total - offset)
            chunk = stream.read(requested)
            if len(chunk) != requested or _INVALID_BYTES.search(chunk):
                raise ValueError("Saved result changed or is not canonical ASCII JSON")
    return chunk.decode("ascii"), total


def read_result(data_dir: Path, result_id: Any, offset: Any = 0) -> dict:
    if not isinstance(result_id, str) or not re.fullmatch(RESULT_ID_PATTERN, result_id):
        raise ValueError("result_id must be 32 lowercase hexadecimal characters")
    if type(offset) is not int or offset < 0:
        raise ValueError("offset must be a nonnegative integer")
    try:
        chunk, total = _read_chunk(data_dir, result_id, offset)
    except OSError as exc:
        raise ValueError(_UNAVAILABLE) from exc
    end = offset + len(chunk)
    return {"status": "ok", "chunk": chunk, "offset": offset,
            "next_offset": end if end < total else None, "total_bytes": total}
