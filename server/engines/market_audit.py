"""Compare public documentation with local source and static pages."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from ..common import (
    atomic_write_text,
    git_head_sha,
    resolve_repo_root,
)
from ..state_db import StateDB
from .market_claims import (
    SourceClaims,
    collect_source_claims,
    declared_event,
    documented_options,
    product_version,
    unreadable_claim_file,
)
from .market_markdown import check_markdown_links, mask_markdown_blocks
from .market_pages import audit_html_seo
from .version_sync import known_versions

AI_SLOP_PHRASES = (
    "delve into",
    "rich tapestry",
    "game-changer",
    "game changer",
    "revolutionary paradigm",
    "seamless synergy",
    "unlock the power of",
    "elevate your workflow",
    "in today's fast-paced world",
)


def _init_marketing_spine(repo: Path, product_name: Optional[str] = None) -> Dict[str, Any]:
    target = repo / ".agents" / "product-marketing.md"
    if target.is_file():
        return {"status": "ok", "created": False, "path": str(target.relative_to(repo))}
    versions = set(known_versions(repo).values())
    version = f"`{versions.pop()}`" if len(versions) == 1 else "Pending release declaration."
    name = product_name or repo.name
    template = (
        f"# Product Marketing Spine: {name}\n\n"
        f"- **Version:** {version}\n"
        "- **ICP:** <target user & job-to-be-done>\n"
        "- **One-Line Positioning:** <concrete outcome, zero hype>\n"
        "- **Differentiation:** <what no single competitor combines>\n\n"
        "## Claims and Evidence\n"
        "- Pending. Record each claim and the source or completed test that supports it.\n\n"
        "## Analytics & Telemetry Events\n"
        "- Pending. Use `- event: <event_name>` to list events for static source checks. Record delivery evidence separately.\n\n"
        "## Launch Channels & Distribution\n"
        "- Clean-room install smoke test pending. Record the quickstart command and result after the test.\n"
    )
    atomic_write_text(target, template)
    return {"status": "ok", "created": True, "path": str(target.relative_to(repo))}


def _check_option_claims(rel: str, text: str, flags: Set[str]) -> List[Dict[str, Any]]:
    issues = []
    for offset, flag in documented_options(text):
        if flag in flags:
            continue
        if flag == "--help":
            # Many CLI frameworks synthesize help. Do not execute the target to find out.
            issues.append({
                "rule": "check-generated-help", "severity": "low", "file": rel,
                "line": text.count("\n", 0, offset) + 1,
                "message": "The source has no literal --help option. The framework may generate it.",
                "remediation": "Confirm the documented command in a clean installation.",
            })
            continue
        issues.append({
            "rule": "unverified-cli-flag",
            "severity": "high",
            "file": rel,
            "line": text.count("\n", 0, offset) + 1,
            "message": f"Documented flag `{flag}` in `{rel}` is missing from scanned source tokens.",
            "remediation": "Verify flag spelling against CLI/installer source or remove stale documentation.",
        })

    return issues


def _check_analytics_claims(rel: str, text: str, events: Set[str]) -> List[Dict[str, Any]]:
    issues = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        event = declared_event(line)
        if event and event not in events:
            issues.append({
                "rule": "uninstrumented-analytics-event", "severity": "medium", "file": rel, "line": line_no,
                "message": f"Declared analytics event `{event}` has no matching quoted literal in scanned source.",
                "remediation": "Check how the event is named in code and verify delivery separately.",
            })
    return issues


def _check_version_claims(rel: str, text: str, actual_versions: Set[str]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        version = product_version(line)
        if version and version not in actual_versions:
            issues.append({
                "rule": "version-claim-drift", "severity": "medium", "file": rel, "line": line_no,
                "message": f"Version `{version}` claimed in `{rel}` differs from manifest version(s) {sorted(actual_versions)}.",
                "remediation": "Run `anvil ship version_sync` or update doc version references.",
            })
    return issues


def _audit_doc_claims(repo: Path, doc: Path, actual_versions: Set[str], source: SourceClaims) -> List[Dict[str, Any]]:
    rel = doc.relative_to(repo).as_posix()
    try:
        text = doc.read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return [unreadable_claim_file(rel)]
    claims, has_fence = mask_markdown_blocks(text)
    issues = check_markdown_links(repo, doc, claims)
    if rel == "README.md" and not has_fence:
        issues.append({
            "rule": "readme-missing-quickstart", "severity": "medium", "file": rel, "line": 1,
            "message": "`README.md` has no fenced install/quickstart block.", "remediation": "Add 1-command install snippet.",
        })
    issues.extend(_check_option_claims(rel, claims, source.options))
    if actual_versions:
        issues.extend(_check_version_claims(rel, claims, actual_versions))
    if rel == ".agents/product-marketing.md":
        issues.extend(_check_analytics_claims(rel, claims, source.events))
    low = claims.lower()
    issues.extend({
        "rule": "anti-slop-copy", "severity": "low", "file": rel, "line": 1,
        "message": f"Generic AI marketing phrase `{phrase}` found in `{rel}`.",
        "remediation": "Replace hype with concrete, verifiable user outcomes and measurements.",
    } for phrase in AI_SLOP_PHRASES if phrase in low)
    return issues


def _summarize_market(repo: Path, docs: List[Path], findings: List[Dict[str, Any]], pages: int) -> Dict[str, Any]:
    high = sum(1 for f in findings if f["severity"] == "high")
    med = sum(1 for f in findings if f["severity"] == "medium")
    status = "fail" if high > 0 else ("warn" if med > 0 else "pass")
    head = git_head_sha(repo)
    summary = (
        f"Static market audit {status.upper()} checked {len(docs)} document(s) and {pages} HTML page(s), "
        f"with {high} high and {med} medium findings. "
        "Benchmarks, command behavior, event delivery, and installs require manual evidence."
    )
    return {
        "status": status, "head_sha": head, "docs_checked": [d.relative_to(repo).as_posix() for d in docs],
        "html_pages_checked": pages,
        "has_marketing_spine": (repo / ".agents" / "product-marketing.md").is_file(),
        "has_llms_txt": (repo / "llms.txt").is_file(),
        "counts": {"high": high, "medium": med, "total": len(findings)},
        "findings": findings, "summary": summary,
    }


def run_market_audit(
    action: str = "audit",
    cwd: Optional[str] = None,
    data_dir: Optional[Path] = None,
    product_name: Optional[str] = None,
    record_receipt: bool = True,
) -> Dict[str, Any]:
    repo = resolve_repo_root(cwd)
    act = (action or "audit").strip().lower()
    if act == "init":
        return _init_marketing_spine(repo, product_name)
    if act != "audit":
        return {"status": "error", "error": f"Unknown market action: {action}"}

    actual_versions: Set[str] = set(known_versions(repo).values())
    source = collect_source_claims(repo)
    docs = [repo / rel for rel in ("README.md", ".agents/product-marketing.md", "llms.txt") if (repo / rel).is_file()]
    issues, pages = audit_html_seo(repo)
    findings = issues + source.findings
    if repo / "README.md" not in docs:
        findings.append({
            "rule": "missing-readme", "severity": "high", "file": "README.md", "line": 1,
            "message": "Missing `README.md`.", "remediation": "Add README with quickstart.",
        })
    for doc in docs:
        findings.extend(_audit_doc_claims(repo, doc, actual_versions, source))
    payload = _summarize_market(repo, docs, findings, pages)
    if record_receipt:
        payload["receipt_digest"] = StateDB(data_dir).record_receipt(repo, "market", payload["status"], payload["summary"], payload, head_sha=payload["head_sha"])["digest"]
    return payload
