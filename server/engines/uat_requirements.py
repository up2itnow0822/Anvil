"""Read requirement IDs from the candidate tree, including paths omitted by sparse checkout."""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Dict, Iterator, List, Optional, Tuple

from ..common import IGNORE_DIRS, iter_source_files, run_proc

REQ_ID_RE = re.compile(r"\bREQ-[A-Z0-9_-]+\b")
TEST_SUFFIXES = (".py", ".js", ".ts", ".tsx", ".go", ".rs", ".sh")
GIT = ["git", "--no-replace-objects"]
GREP_MATCH = re.compile(r"([^\0]+)\0([^\n]+)\n")


def _spec(repo: Path, path: str, head: Optional[str]) -> Optional[str]:
    if head:
        code, entry, _ = run_proc([*GIT, "ls-tree", "-z", head, "--", path], cwd=repo)
        if code:
            raise ValueError("Could not read the candidate tree for requirement coverage.")
        if not entry:
            return None
        if not entry.startswith(("100644 blob ", "100755 blob ")):
            raise ValueError("The committed specification must be a regular file.")
        code, text, _ = run_proc([*GIT, "cat-file", "blob", f"{head}:{path}"], cwd=repo)
        if code:
            raise ValueError("Could not read the committed specification.")
        return text
    local = repo / path
    return local.read_text(encoding="utf-8", errors="ignore") if local.is_file() else None


def _committed_tests(repo: Path, head: str) -> Iterator[Tuple[str, str]]:
    patterns = [f":(icase)*{suffix}" for suffix in TEST_SUFFIXES]
    command = [
        *GIT, "grep", "-H", "--no-color", "--no-heading", "--no-break", "--no-column",
        "--no-line-number", "-I", "-z", "-E", "-o", "-w", "REQ-[A-Z0-9_-]+", head, "--", *patterns,
    ]
    code, matches, _ = run_proc(command, cwd=repo)
    if code not in (0, 1):
        raise ValueError("Could not check requirement references in committed tests.")
    offset = 0
    while offset < len(matches):
        match = GREP_MATCH.match(matches, offset)
        if not match or not match[1].startswith(head + ":"):
            raise ValueError("Unexpected Git output while reading committed test references.")
        offset = match.end()
        rel = match[1][len(head) + 1:]
        dirs = PurePosixPath(rel).parts[:-1]
        if any(d in IGNORE_DIRS or d.startswith(".anvil-") for d in dirs):
            continue
        if "test" in rel.lower():
            yield rel, match[2]


def _local_tests(repo: Path) -> Iterator[Tuple[str, str]]:
    for path in iter_source_files(repo, TEST_SUFFIXES):
        rel = path.relative_to(repo).as_posix()
        if "test" in rel.lower():
            for requirement in REQ_ID_RE.findall(path.read_text(encoding="utf-8", errors="ignore")):
                yield rel, requirement


def requirement_coverage(repo: Path, path: str, head: Optional[str]) -> Optional[Dict[str, List[str]]]:
    revision = None if head == "NO_GIT_HEAD" else head
    spec = _spec(repo, path, revision)
    if spec is None:
        return None
    covered = {req: [] for req in sorted(set(REQ_ID_RE.findall(spec)))}
    if covered:
        tests = _committed_tests(repo, revision) if revision else _local_tests(repo)
        for rel, req in tests:
            if rel != path and req in covered and rel not in covered[req]:
                covered[req].append(rel)
    return covered
