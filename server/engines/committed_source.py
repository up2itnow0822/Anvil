"""Read committed Git paths and materialize their exact local blob contents."""
from __future__ import annotations

import hashlib
import ntpath
import os
import subprocess
import tempfile
import unicodedata
from pathlib import Path, PurePosixPath
from typing import Any, BinaryIO, Dict, Tuple

Entries = Dict[str, Tuple[str, str]]
GIT = ["git", "--no-replace-objects"]
DIRECTORY_MODE = "040000"
_WINDOWS_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    prefix + digit for prefix in ("COM", "LPT") for digit in "123456789\u00b9\u00b2\u00b3"
}


def git_environment() -> Dict[str, str]:
    # Missing objects must be reported locally, including in partial clones.
    return dict(os.environ, LC_ALL="C", GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="")


def read_git(repo: Path, *args: str) -> bytes:
    return subprocess.run(
        [*GIT, *args], cwd=repo, env=git_environment(), capture_output=True, timeout=30, check=True,
    ).stdout


def _git_metadata_present(repo: Path) -> bool:
    if os.environ.get("GIT_DIR") or ((repo / "HEAD").is_file() and (repo / "objects").is_dir()):
        return True
    for parent in (repo, *repo.parents):
        try:
            (parent / ".git").lstat()
        except FileNotFoundError:
            continue
        return True
    return False


def has_git_source(repo: Path) -> bool:
    try:
        read_git(repo, "rev-parse", "--git-dir")
    except FileNotFoundError:
        if not _git_metadata_present(repo):
            return False
        raise
    except subprocess.CalledProcessError as exc:
        if b"not a git repository" in exc.stderr and not _git_metadata_present(repo):
            return False
        raise
    return True


def committed_head(repo: Path) -> str:
    return read_git(repo, "rev-parse", "--verify", "HEAD^{commit}").strip().decode("ascii")


def tree_identity(repo: Path, head: str) -> Tuple[str, str]:
    tree = read_git(repo, "rev-parse", "--verify", head + "^{tree}").strip().decode("ascii")
    if len(head) not in (40, 64) or len(tree) != len(head):
        raise ValueError("Expected SHA-1 or SHA-256 Git objects.")
    return tree, "sha1" if len(head) == 40 else "sha256"


def tree_entries(repo: Path, tree: str) -> Entries:
    raw = read_git(repo, "ls-tree", "-rtz", "--full-tree", tree)
    entries: Entries = {}
    for record in raw.split(b"\0"):
        if record:
            header, raw_name = record.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split()
            name = raw_name.decode("utf-8")
            if name in entries:
                raise ValueError(f"Git reported a duplicate committed path: {name!r}.")
            entries[name] = mode, oid
    return entries


def _windows_reserved(part: str) -> bool:
    if part.endswith((".", " ")) or any(char in ':<>"|?*' or ord(char) < 32 for char in part):
        return True
    check = getattr(ntpath, "isreserved", None)
    if check is not None:
        return check(part)
    return part.partition(".")[0].rstrip(" ").upper() in _WINDOWS_DEVICE_NAMES


def _committed_path(name: str) -> PurePosixPath:
    path = PurePosixPath(name)
    if "\\" in name or path.is_absolute() or not path.parts or str(path) != name:
        raise ValueError(f"Cannot prepare an ambiguous committed path: {name!r}.")
    if any(part.casefold() in ("..", ".git") for part in path.parts):
        raise ValueError(f"Cannot prepare a reserved committed path: {name!r}.")
    if os.name == "nt" and any(map(_windows_reserved, path.parts)):
        raise ValueError(f"Cannot prepare a path reserved on Windows: {name!r}.")
    return path


def _check_names(entries: Entries) -> None:
    seen = {}
    for name, (mode, _) in entries.items():
        path = _committed_path(name)
        for component in (path, *path.parents):
            key = unicodedata.normalize("NFC", str(component)).casefold()
            identity = (component, component == path and mode != DIRECTORY_MODE)
            if seen.setdefault(key, identity) != identity:
                raise ValueError("Cannot prepare ambiguous file or directory names after case and Unicode folding.")


def check_regular_tree(entries: Entries, operation: str) -> None:
    if any(mode not in ("100644", "100755", DIRECTORY_MODE) for mode, _ in entries.values()):
        raise ValueError(f"{operation} requires regular files. Review symlinks and gitlinks separately.")
    if not entries:
        raise ValueError(f"{operation} requires a commit with at least one file.")
    _check_names(entries)


def blob_hasher(size: int, algorithm: str) -> Any:
    digest = hashlib.new(algorithm, usedforsecurity=False)
    digest.update(f"blob {size}\0".encode("ascii"))
    return digest


def _write_blob(stream: BinaryIO, path: Path, mode: str, oid: str, algorithm: str) -> None:
    header = stream.readline().split()
    if len(header) != 3 or header[:2] != [oid.encode("ascii"), b"blob"]:
        raise ValueError(f"Git could not supply committed blob {oid}. Check or restore local objects.")
    size = int(header[2])
    digest = blob_hasher(size, algorithm)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as dest:
        remaining = size
        while remaining:
            chunk = stream.read(min(remaining, 1024 * 1024))
            if not chunk:
                raise ValueError(f"Git supplied an incomplete blob {oid}. Check or restore local objects.")
            remaining -= len(chunk)
            digest.update(chunk)
            dest.write(chunk)
    if stream.read(1) != b"\n" or digest.hexdigest() != oid:
        raise ValueError(f"Git supplied invalid bytes for blob {oid}. Check or restore local objects.")
    path.chmod(0o755 if mode == "100755" else 0o644)


def materialize_tree(repo: Path, dest: Path, entries: Entries, algorithm: str) -> None:
    check_regular_tree(entries, "Clean-room smoke")
    dest.mkdir()
    # Use raw blobs so local checkout filters and archive attributes cannot change the candidate.
    queries = "".join(oid + "\n" for mode, oid in entries.values() if mode != DIRECTORY_MODE).encode("ascii")
    with tempfile.TemporaryFile(dir=dest.parent) as blobs:
        subprocess.run([*GIT, "cat-file", "--batch"], cwd=repo, env=git_environment(), input=queries,
                       stdout=blobs, stderr=subprocess.PIPE, timeout=120, check=True)
        blobs.seek(0)
        for name, (mode, oid) in entries.items():
            path = dest / name
            if mode == DIRECTORY_MODE:
                path.mkdir(parents=True, exist_ok=True)
            else:
                _write_blob(blobs, path, mode, oid, algorithm)
        if blobs.read(1):
            raise ValueError("Git reported unexpected blob data. Check or restore local objects.")
