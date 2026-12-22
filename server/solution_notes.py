"""Create exclusive solution Markdown files and build literal FTS5 queries."""
from __future__ import annotations

import contextlib
import itertools
import os
import sqlite3
import time
from pathlib import Path
from typing import Iterator, Set, TextIO, Tuple


def _open_unused(repo: Path, stem: Path, reserved: Set[str]) -> Tuple[Path, TextIO]:
    number = 0
    while True:
        number += 1
        suffix = "" if number == 1 else f"-{number}"
        relative = stem.with_name(f"{stem.name}{suffix}.md")
        if str(relative) in reserved:
            continue
        try:
            return relative, (repo / relative).open("x", encoding="utf-8")
        except FileExistsError:
            continue


@contextlib.contextmanager
def solution_markdown(conn: sqlite3.Connection, repo: Path, title: str,
                      tags: str, body: str) -> Iterator[str]:
    """Remove only the new note if writing the file or committing its row fails."""
    date = time.strftime("%Y-%m-%d")
    slug = "".join(ch if ch.isalnum() else "-" for ch in title.lower()).strip("-")[:48] or "solution"
    stem = Path("docs", "solutions", f"{date}-{slug}")
    (repo / stem.parent).mkdir(parents=True, exist_ok=True)
    # A temporarily missing tracked file still belongs to its original row.
    reserved = {row[0] for row in conn.execute(
        "SELECT file_path FROM solutions WHERE repo_root = ? AND file_path LIKE ?",
        (str(repo), str(stem) + "%"),
    )}
    relative, handle = _open_unused(repo, stem, reserved)
    created = os.fstat(handle.fileno())
    try:
        with handle:
            safe_title = title.replace('"', "")
            handle.write(f'---\ntitle: "{safe_title}"\ndate: {date}\ntags: [{tags}]\n---\n\n# {title}\n\n{body}\n')
        yield str(relative)
    except BaseException:
        path = repo / relative
        with contextlib.suppress(FileNotFoundError):
            if os.path.samestat(created, path.lstat()):
                path.unlink()
        raise


def literal_fts_query(query: str) -> str:
    """Let the index tokenizer process punctuation within each literal phrase."""
    terms = (term for term in query.split() if any(ch.isalnum() for ch in term))
    quoted = ['"' + term.replace('"', '""') + '"' for term in itertools.islice(terms, 8)]
    return " OR ".join(quoted)
