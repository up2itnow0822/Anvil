"""Measure a Git change for planning. Keep this work off the stop hook's hot path."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterator, Optional

_MAX_REPORT = 8 * 1024 * 1024
_MAX_NEW_BYTES = 8 * 1024 * 1024
_MAX_NEW_FILES = 1024
_RENAME_LIMIT = 1024
_TIMEOUT = 5.0


@dataclass(frozen=True)
class ChangeScope:
    files: int
    lines: Optional[int]
    basis: str
    complete: bool = True


@dataclass
class _Inventory:
    revision: str = ""
    tracked: set[bytes] = field(default_factory=set)
    absent: set[bytes] = field(default_factory=set)
    new: set[bytes] = field(default_factory=set)
    intent: set[bytes] = field(default_factory=set)
    conflicts: set[bytes] = field(default_factory=set)
    unstaged_moves: dict[bytes, bytes] = field(default_factory=dict)
    index_blobs: dict[bytes, tuple[bytes, bytes]] = field(default_factory=dict)
    files_left: int = _MAX_NEW_FILES
    bytes_left: int = _MAX_NEW_BYTES
    limits: set[str] = field(default_factory=set)
    staged: bool = False
    unstaged: bool = False
    may_move: bool = False
    count_complete: bool = True

    @property
    def count(self) -> int:
        return len(self.tracked | self.new)


@dataclass(frozen=True)
class _TemporaryIndex:
    path: Path
    alternate: str


def _git(root: Path, deadline: float, *args: str, input_data: Optional[bytes] = None,
         index: Optional[_TemporaryIndex] = None) -> bytes:
    """Use NUL records to keep literal paths. Bound memory and share a deadline."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    options = ["-c", f"diff.renameLimit={_RENAME_LIMIT}", "-c", f"status.renameLimit={_RENAME_LIMIT}",
               "-c", "diff.autoRefreshIndex=false"]
    env = dict(os.environ, GIT_NO_LAZY_FETCH="1")
    if index is not None:
        env.update(GIT_INDEX_FILE=str(index.path), GIT_OBJECT_DIRECTORY=str(index.path.parent / "objects"),
                   GIT_ALTERNATE_OBJECT_DIRECTORIES=index.alternate)
        options += ["-c", "core.splitIndex=false", "-c", "core.fsmonitor=false",
                    "-c", "maintenance.auto=false", "-c", "gc.auto=0",
                    "-c", f"core.hooksPath={index.path.parent.as_posix()}"]
    with tempfile.TemporaryFile() as report:
        subprocess.run(
            ["git", "--no-optional-locks", *options, *args], cwd=root, env=env,
            stdin=subprocess.DEVNULL if input_data is None else None, input=input_data,
            stdout=report, stderr=subprocess.DEVNULL, check=True, timeout=remaining,
        )
        if report.tell() > _MAX_REPORT:
            raise OSError("Git report too large")
        report.seek(0)
        return report.read()


def _records(data: bytes) -> Iterator[bytes]:
    if data and not data.endswith(b"\0"):
        raise ValueError("Incomplete Git report")
    return iter(data.split(b"\0")[:-1])


def _inventory(root: Path, deadline: float, index: Optional[_TemporaryIndex] = None) -> _Inventory:
    summary = _Inventory()
    records = _records(_git(root, deadline, "status", "--porcelain=v2", "-z", "--branch",
                            "--no-ahead-behind", "--untracked-files=all", "--renames", "--ignore-submodules=none",
                            index=index))
    for record in records:
        if record.startswith(b"# branch.oid "):
            summary.revision = record[13:].decode("ascii")
        elif record.startswith(b"? "):
            summary.new.add(record[2:])
        elif not record.startswith(b"# "):
            _tracked_record(summary, record, records)
    if not summary.revision:
        raise ValueError("No Git revision")
    if summary.may_move and summary.count > _RENAME_LIMIT:
        summary.limits.add("rename detection limit")
        summary.count_complete = False
    return summary


def _tracked_record(summary: _Inventory, record: bytes, records: Iterator[bytes]) -> None:
    # Porcelain v2 uses one extra field for a rename score and two for conflicts.
    kind = record[:1]
    width = {b"1": 8, b"2": 9, b"u": 10}.get(kind)
    if not width:
        raise ValueError("Unknown Git record")
    parts = record.split(b" ", width)
    path = parts[width]
    if parts[1][1:] == b"A":
        summary.intent.add(path)
    origin = next(records) if kind == b"2" else path
    if parts[1][1:] == b"R":
        summary.unstaged_moves[path] = origin
    if kind != b"u" and parts[4][:3] in (b"100", b"120"):
        # Porcelain v2 reports the full index blob ID, even for a path that
        # moved again or vanished on disk. Intent-to-add has no index mode.
        indexed = summary.unstaged_moves.get(path, path)
        summary.index_blobs[indexed] = (parts[4][:3], parts[7])
    summary.tracked.add(path)
    summary.staged |= parts[1][:1] != b"."
    summary.unstaged |= parts[1][1:] != b"."
    summary.may_move |= b"D" in parts[1] or kind == b"2"
    if kind == b"u":
        summary.limits.add("unmerged files")
        summary.conflicts.add(path)
    elif parts[5] == b"000000":
        # An abandoned intent-to-add entry can look like a deletion in status.
        summary.absent.add(path)
    elif parts[2] != b"N..." or {b"120000", b"160000"}.intersection(parts[3:6]):
        summary.limits.add("symbolic links or submodules")


def _file_modes(header: bytes, records: Iterator[bytes], limits: set[str]) -> tuple[bytes, tuple[bytes, bytes]]:
    """Raw diff headers precede numstat in the same NUL-delimited report."""
    before, after, _, _, status = header[1:].split()
    valid = {b"000000", b"100644", b"100755", b"120000", b"160000"}
    if before not in valid or after not in valid:
        raise ValueError("Invalid Git file mode")
    if {before, after} & {b"120000", b"160000"}:
        limits.add("symbolic links or submodules")
    path = next(records)
    if status.startswith((b"R", b"C")):
        path = next(records)
    return path, (before, after)


def _regular_lines(count: bytes, mode: bytes) -> int:
    """Count just the regular side of a file type change, excluding link text."""
    return int(count) if mode.startswith(b"100") else 0


def _numstat(data: bytes, excluded: set[bytes], limits: set[str], paths: dict[bytes, bytes]) -> int:
    records = _records(data)
    modes: dict[bytes, tuple[bytes, bytes]] = {}
    lines = 0
    for record in records:
        if record.startswith(b":"):
            path, modes_for_path = _file_modes(record, records, limits)
            modes[path] = modes_for_path
            continue
        added, deleted, path = record.split(b"\t", 2)
        # The same file may have different destinations in the index and on disk.
        # For renames, the first extra field always identifies its name at HEAD.
        origin = path or next(records)
        if not path:
            path = next(records)
        paths[path] = origin
        if path not in modes:
            raise ValueError("Missing Git file modes")
        before, after = modes.pop(path)
        if added == b"-" or deleted == b"-":
            limits.add("binary content")
        elif path not in excluded:
            lines += _regular_lines(added, after) + _regular_lines(deleted, before)
    # With autoRefreshIndex off Git may list a modification in --raw but
    # omit it from --numstat when the worktree matches HEAD byte for byte.
    if any(before != after for before, after in modes.values()):
        raise ValueError("Missing Git line counts")
    return lines


def _bounded_paths(root: Path, names: set[bytes], change: _Inventory, deadline: float) -> set[bytes]:
    """Use bounded files and link identities without following their targets."""
    eligible: set[bytes] = set()
    for name in sorted(names):
        if not change.files_left or time.monotonic() >= deadline:
            change.limits.add("new file scan limit")
            break
        change.files_left -= 1
        try:
            meta = (root / os.fsdecode(name)).lstat()
        except OSError:
            change.limits.add("unreadable files")
            continue
        if stat.S_ISLNK(meta.st_mode):
            # Git compares the link itself. Its text is not a source line.
            eligible.add(name)
            change.limits.add("symbolic links or submodules")
        elif not stat.S_ISREG(meta.st_mode):
            change.limits.add("non-regular files")
        elif meta.st_size > change.bytes_left:
            change.limits.add("new file byte limit")
        else:
            eligible.add(name)
            change.bytes_left -= meta.st_size
    return eligible


def _working_diff(root: Path, deadline: float, args: tuple[str, ...], names: set[bytes], change: _Inventory) -> bytes:
    """Give Git a private index so an editor move can match its deleted source.

    Intent-to-add entries make these files visible to Git without staging their
    contents. Git can only write to the disposable index and object directory.
    """
    if not names:
        return _git(root, deadline, *args)
    with tempfile.TemporaryDirectory(prefix="anvil-scope-") as folder:
        private = Path(folder).resolve() / "index"
        raw = _git(root, deadline, "rev-parse", "--git-path", "index").removesuffix(b"\n")
        current = root / os.fsdecode(raw)
        if current.is_file():
            # Git uses the index timestamp to detect same-size edits made within
            # one clock tick. Keep it paired with the bytes from the same file.
            with current.open("rb") as original, private.open("xb") as copy:
                stamp = os.fstat(original.fileno()).st_mtime_ns
                shutil.copyfileobj(original, copy)
            os.utime(private, ns=(stamp, stamp))
        index = _temporary_index(root, deadline, private)
        entries = b"\0".join(sorted(names)) + b"\0"
        # add -N refreshes the empty blob's timestamp if it finds it in an
        # alternate. Give it a private copy before exposing the original.
        _git(root, deadline, "hash-object", "-w", "--stdin", input_data=b"", index=_TemporaryIndex(private, ""))
        _git(root, deadline, "--literal-pathspecs", "add", "-N", "--pathspec-from-file=-", "--pathspec-file-nul",
             input_data=entries, index=index)
        if change.staged and change.may_move:
            # Extra candidates can change which copy Git identifies as a move.
            change.unstaged_moves = _inventory(root, deadline, index).unstaged_moves
        return _git(root, deadline, *args, index=index)


def _temporary_index(root: Path, deadline: float, path: Path) -> _TemporaryIndex:
    (path.parent / "objects").mkdir()
    raw = _git(root, deadline, "rev-parse", "--git-path", "objects").removesuffix(b"\n")
    source = (root / os.fsdecode(raw)).resolve().as_posix()
    # Git accepts C-quoted alternate paths, including path separators and newlines.
    quoted = '"' + "".join(f"\\{byte:03o}" for byte in os.fsencode(source)) + '"'
    extra = os.environ.get("GIT_ALTERNATE_OBJECT_DIRECTORIES")
    return _TemporaryIndex(path, os.pathsep.join((quoted, extra)) if extra else quoted)


def _measure(root: Path, change: _Inventory, deadline: float) -> ChangeScope:
    revision = change.revision
    if revision == "(initial)":
        # The empty tree's identity depends on the repository's object format.
        revision = _git(root, deadline, "hash-object", "-t", "tree", "--stdin").decode("ascii").strip()
    args = ("diff", "--raw", "--numstat", "-z", "--no-ext-diff", "--no-textconv", "--find-renames",
            "--ita-invisible-in-index", "--ignore-submodules=none")
    replaced = change.new & change.tracked
    if replaced:
        change.limits.add("staged deletions with untracked replacements")
    eligible = _bounded_paths(root, change.new, change, deadline)
    omitted = change.new - eligible
    working_paths: dict[bytes, bytes] = {}
    net_diff = _working_diff(root, deadline, (*args, revision, "--"), eligible, change)
    net = _numstat(net_diff, change.conflicts | (replaced & omitted), change.limits, working_paths)
    staged_paths: dict[bytes, bytes] = {}
    staged = 0
    if change.staged:
        if change.unstaged or change.new:
            staged_diff = _git(root, deadline, *args, "--cached", revision, "--")
            staged = _numstat(staged_diff, change.conflicts, change.limits, staged_paths)
        else:
            staged, staged_paths = net, working_paths
    measured = _count_paths(root, deadline, working_paths, staged_paths, change, eligible)
    # A skipped replacement shares its deleted name unless Git has already
    # matched the original to a different destination in the working tree.
    moved = {origin for path, origin in working_paths.items() if path != origin}
    omitted -= replaced - moved
    if change.may_move and omitted:
        change.count_complete = False
    count = measured + len(omitted)
    basis = f"Counted {net} added or deleted lines in the working tree and {staged} staged. Using the larger count."
    if change.limits:
        basis += " Measurement limited by " + ", ".join(sorted(change.limits)) + "."
    return ChangeScope(count, max(net, staged), basis, not change.limits)


def _live_blobs(root: Path, deadline: float, names: set[bytes]) -> dict[bytes, tuple[bytes, bytes]]:
    """Ask Git for normalized identities in an empty, candidate-only index."""
    with tempfile.TemporaryDirectory(prefix="anvil-match-") as folder:
        private = Path(folder).resolve()
        (private / "objects").mkdir()
        # An alternate would let update-index refresh existing loose objects.
        index = _TemporaryIndex(private / "index", "")
        entries = b"\0".join(sorted(names)) + b"\0"
        _git(root, deadline, "update-index", "--add", "-z", "--stdin", input_data=entries, index=index)
        raw = _git(root, deadline, "ls-files", "--stage", "-z", index=index)
    blobs = {}
    for record in _records(raw):
        header, path = record.split(b"\t", 1)
        mode, oid, _ = header.split()
        blobs[path] = (mode[:3], oid)
    if names != blobs.keys():
        raise ValueError("Incomplete Git file identities")
    return blobs


def _find_destination(start: bytes, indexed: dict[bytes, tuple[bytes, bytes]],
                      by_blob: dict[tuple[bytes, bytes], list[bytes]], owners: dict[bytes, bytes]) -> bool:
    """Find a free destination, reassigning earlier matches only along a complete chain."""
    pending = [start]
    previous: dict[bytes, tuple[bytes, bytes]] = {}
    seen = set()
    for source in pending:
        blob = indexed[source]
        options = [source] if source in owners else []
        if blob not in seen:
            seen.add(blob)
            options.extend(by_blob.get(blob, []))
        for dest in options:
            owner = owners.get(dest)
            if owner is None:
                owners[dest] = source
                while source != start:
                    source, dest = previous[source]
                    owners[dest] = source
                return True
            if owner not in previous:
                previous[owner] = source, dest
                pending.append(owner)
    return False


def _match_occupied(root: Path, deadline: float, change: _Inventory, eligible: set[bytes],
                    remaining: set[bytes], unmatched: set[bytes]) -> int:
    """Recover exact moves hidden by another file occupying a staged name."""
    moved = remaining & change.index_blobs.keys()
    missing = moved - unmatched
    continuing = moved & unmatched
    free = (unmatched - remaining) & (eligible | change.intent | change.index_blobs.keys())
    if not missing or not free:
        return 0
    possible = continuing | free
    candidates = (eligible & possible) | _bounded_paths(root, possible - eligible, change, deadline)
    if candidates != possible:
        change.count_complete = False
        return 0
    by_blob: dict[tuple[bytes, bytes], list[bytes]] = {}
    for path, blob in _live_blobs(root, deadline, candidates).items():
        by_blob.setdefault(blob, []).append(path)
    # A same-name rewrite already accounts for one entry. Only displace it
    # when another destination exists for its original contents.
    owners = {name: name for name in continuing}
    recovered = 0
    for name in sorted(missing):
        if time.monotonic() >= deadline:
            raise TimeoutError
        recovered += _find_destination(name, change.index_blobs, by_blob, owners)
    return recovered


def _count_paths(root: Path, deadline: float, working: dict[bytes, bytes], staged: dict[bytes, bytes],
                 change: _Inventory, eligible: set[bytes]) -> int:
    """Count live destinations, then staged changes and deletions with no destination."""
    # With intent-to-add, status can report both legs of a rename separately.
    # The intermediate path is no longer a live file.
    live = (change.tracked - change.absent) | eligible
    live.difference_update(change.unstaged_moves.values())
    indexed = {origin: dest for dest, origin in staged.items()}
    # Retain each changed index entry, including additions and tracked edits.
    # If an existing file gains another's contents, its own identity still
    # needs a destination before the change can count as a move.
    # Status alone cannot distinguish an abandoned intent-to-add from a
    # deleted empty file. Only a diff may supply the absent entries.
    remaining = staged.keys() | (change.index_blobs.keys() & live)
    for path in working.keys() - live:
        origin = working[path]
        remaining.add(indexed.get(origin, origin))
    # Match index-to-disk moves first. Git may pair the same source with a
    # different destination in the net diff when multiple blobs are identical.
    remaining.difference_update(change.unstaged_moves.values())
    unmatched = live - change.unstaged_moves.keys()
    for path in tuple(unmatched):
        origin = working.get(path, path)
        source = indexed.get(origin, origin)
        # A restored original can disappear entirely from the net diff.
        if source in remaining and (path != origin or path not in working):
            remaining.remove(source)
            unmatched.remove(path)
    recovered = _match_occupied(root, deadline, change, eligible, remaining, unmatched)
    return len(live) + len(remaining - unmatched) - recovered


def measure_scope(root: Optional[Path], files: Optional[list[str]], estimate: Optional[int]) -> ChangeScope:
    """Preserve explicit zeroes and planned paths independently of checkout state."""
    if files is not None:
        if estimate is None:
            return ChangeScope(
                len(files), None, "No line estimate supplied. Sized from listed files and task keywords only.",
                complete=False,
            )
        return ChangeScope(len(files), estimate, "Planned file list. Provided line estimate.")
    deadline = time.monotonic() + _TIMEOUT
    count = 0
    try:
        if root is None:
            raise ValueError("No repository")
        change = _inventory(root, deadline)
        count = change.count
        if estimate is not None:
            if change.may_move:
                count = _measure(root, change, deadline).files
            basis = "Git file count and provided line estimate."
            if not change.count_complete:
                basis += " Some moves could not be matched."
            return ChangeScope(count, estimate, basis, change.count_complete)
        if not count:
            return ChangeScope(0, 0, "Git has no local changes.")
        return _measure(root, change, deadline)
    except (OSError, subprocess.SubprocessError, IndexError, ValueError, StopIteration):
        return ChangeScope(count, estimate or 0, "Git could not measure all local changes.", False)
