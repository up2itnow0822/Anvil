"""Build release notes from a complete, resolved Git range."""
from __future__ import annotations

import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, List, Optional


def _git(repo: Path, *args: str) -> str:
    # Read the committed graph without local replacements or legacy grafts.
    result = subprocess.run(
        ["git", "--no-replace-objects", "-c", "core.warnAmbiguousRefs=true",
         "-c", "advice.graftFileDeprecated=false", *args],
        cwd=repo,
        env={**os.environ, "GIT_GRAFT_FILE": os.devnull, "GIT_NO_LAZY_FETCH": "1"},
        capture_output=True,
        timeout=10,
        check=False,
    )
    # Git can warn about ambiguous names while still returning an object ID.
    if result.returncode or result.stderr:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise ValueError(f"Git {args[0]} failed: {detail or f'exit {result.returncode}'}")
    return result.stdout.decode("utf-8")


def _resolve_commit(repo: Path, revision: str) -> str:
    try:
        oid = _git(repo, "rev-parse", "--verify", "--end-of-options", f"{revision}^{{commit}}").strip()
    except ValueError as exc:
        raise ValueError(f"Cannot resolve {revision!r} as a single Git commit: {exc}") from exc
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", oid):
        raise ValueError(f"Cannot resolve {revision!r} as a single Git commit.")
    return oid


def _previous_tag(repo: Path, head: str) -> Optional[str]:
    # A long description is <tag>-<distance>-g<id>, or just <id> without a reachable tag.
    description = _git(repo, "describe", "--tags", "--always", "--long", "--abbrev=12", head).strip()
    tagged = re.fullmatch(r"(.+)-[0-9]+-g[0-9a-f]+", description)
    if tagged:
        return tagged[1]
    if re.fullmatch(r"[0-9a-f]+", description):
        return None
    raise ValueError("Git returned an unrecognized release tag description.")


def _classify_subject(subject: str) -> str:
    lower = subject.lower()
    if any(word in lower for word in ("fix", "bug", "patch", "security")):
        return "Fixed"
    if any(word in lower for word in ("feat", "add", "new", "init")):
        return "Added"
    return "Changed"


def _read_entries(repo: Path, revision_range: str) -> List[str]:
    output = _git(
        repo, "log", "-z", "--format=%h%x00%s", "--encoding=UTF-8",
        "--no-notes", "--no-show-signature", "--no-color", "--no-decorate", "--no-follow",
        revision_range, "--",
    )
    if not output:
        return []
    fields = output.split("\0")
    if fields.pop() or len(fields) % 2:
        raise ValueError("Git returned incomplete changelog records.")
    return fields


def _render(entries: List[str]) -> str:
    buckets: Dict[str, List[str]] = {"Added": [], "Fixed": [], "Changed": []}
    for oid, subject in zip(entries[::2], entries[1::2]):
        if not re.fullmatch(r"[0-9a-f]{4,64}", oid):
            raise ValueError("Git returned an invalid changelog commit ID.")
        buckets[_classify_subject(subject)].append(f"- {oid} {subject}".rstrip())
    markdown = [f"## Unreleased ({time.strftime('%Y-%m-%d')})"]
    for heading, items in buckets.items():
        if items:
            markdown.extend([f"\n### {heading}", *items])
    return "\n".join(markdown)


def build_changelog(repo: Path, since_ref: Optional[str] = None) -> Dict[str, Any]:
    """Return release notes tied to the resolved HEAD and optional base commit."""
    try:
        head = _resolve_commit(repo, "HEAD")
        if _git(repo, "rev-parse", "--is-shallow-repository").strip() != "false":
            raise ValueError("A complete Git history is required to generate a changelog. Unshallow the repository first.")
        if since_ref is None:
            tag = _previous_tag(repo, head)
            base = _resolve_commit(repo, f"refs/tags/{tag}") if tag else None
            since_ref = tag
        else:
            base = _resolve_commit(repo, since_ref)
        entries = _read_entries(repo, f"{base}..{head}" if base else head)
        return {
            "status": "ok",
            "since": since_ref or "initial",
            "since_sha": base,
            "head_sha": head,
            "commit_count": len(entries) // 2,
            "markdown": _render(entries),
        }
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        return {"status": "error", "error": str(exc)}
