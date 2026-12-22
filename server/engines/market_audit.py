"""Stage 6 Market & GTM code-truth verifier: claims, CLI flags, versions, SEO/AEO/GEO, llms.txt, analytics."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ..common import (
    atomic_write_text,
    git_head_sha,
    iter_source_files,
    resolve_repo_root,
)
from ..state_db import StateDB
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

LONG_OPTION = r"--[a-z][a-z0-9_-]*(?:\.[a-z0-9_-]+)*"
FLAG_REF_RE = re.compile(rf"`({LONG_OPTION})`")
SOURCE_FLAG_RE = re.compile(rf"(?<![\w-]){LONG_OPTION}(?![\w/-]|\.\w)")
MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
SEMVER_MENTION_RE = re.compile(r"\bv?(\d+\.\d+\.\d+)\b")
ANALYTICS_EVENT_RE = re.compile(r"(?m)^-\s*event:\s*`?([A-Za-z0-9_.:-]+)`?")


def _collect_code_corpus(repo: Path) -> Tuple[str, Set[str]]:
    chunks: List[str] = []
    flags: Set[str] = set()
    for fpath in iter_source_files(repo, (".py", ".js", ".ts", ".tsx", ".sh", ".ps1", ".go", ".rs", ".json")):
        rel = fpath.relative_to(repo).as_posix()
        if rel.startswith(("docs/", "uat/", "tests/")):
            continue
        try:
            source = fpath.read_text(encoding="utf-8", errors="ignore")
            chunks.append(source)
            flags.update(SOURCE_FLAG_RE.findall(source))
        except OSError:
            pass
    return "\n".join(chunks), flags


def _check_markdown_links(repo: Path, doc_path: Path, text: str) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    rel_doc = str(doc_path.relative_to(repo))
    for match in MD_LINK_RE.finditer(text):
        target = match.group(1).strip()
        if not target or target.startswith(("http://", "https://", "mailto:", "#", "customization://", "antigravity://", "file://")):
            continue
        clean_target = target.split("#", 1)[0].split("?", 1)[0]
        if not clean_target:
            continue
        resolved = (doc_path.parent / clean_target).resolve()
        if not resolved.exists():
            line = text.count("\n", 0, match.start()) + 1
            issues.append({
                "rule": "broken-doc-link",
                "severity": "high",
                "file": rel_doc,
                "line": line,
                "message": f"Broken relative link `{target}` in `{rel_doc}`.",
                "remediation": "Fix the link target or create the referenced file.",
            })
    return issues


def _audit_html_seo(repo: Path) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    html_files = iter_source_files(repo, (".html",))
    for fpath in html_files[:10]:
        rel = fpath.relative_to(repo).as_posix()
        if rel.startswith(("tests/", "uat/")):
            continue
        text = fpath.read_text(encoding="utf-8", errors="ignore")
        low = text.lower()
        if "<html" not in low:
            continue
        if "<title>" not in low:
            issues.append({"rule": "seo-missing-title", "severity": "medium", "file": rel, "line": 1, "message": "HTML page missing `<title>`."})
        if 'name="description"' not in low and "name='description'" not in low:
            issues.append({"rule": "seo-missing-meta-desc", "severity": "medium", "file": rel, "line": 1, "message": "HTML page missing meta description."})
        if 'property="og:title"' not in low:
            issues.append({"rule": "seo-missing-og", "severity": "low", "file": rel, "line": 1, "message": "HTML page missing OpenGraph `og:title`."})
        if 'application/ld+json' not in low:
            issues.append({"rule": "aeo-missing-jsonld", "severity": "low", "file": rel, "line": 1, "message": "HTML page missing JSON-LD structured data for AEO/GEO."})
    return issues


def _init_marketing_spine(repo: Path, product_name: Optional[str] = None) -> Dict[str, Any]:
    target = repo / ".agents" / "product-marketing.md"
    if target.is_file():
        return {"status": "ok", "created": False, "path": str(target.relative_to(repo))}
    versions = known_versions(repo)
    ver = next(iter(versions.values()), "1.0.0")
    name = product_name or repo.name
    template = (
        f"# Product Marketing Spine: {name}\n\n"
        f"- **Version:** `{ver}`\n"
        "- **ICP:** <target user & job-to-be-done>\n"
        "- **One-Line Positioning:** <concrete outcome, zero hype>\n"
        "- **Differentiation:** <what no single competitor combines>\n\n"
        "## Verified Claims Ledger\n"
        "- Claim 1: <metric/capability> — source: `<file or test command>`\n\n"
        "## Analytics & Telemetry Events\n"
        "*(List `- event: <event_name>` lines to verify instrumentation against source code)*\n\n"
        "## Launch Channels & Distribution\n"
        "- Primary install / quickstart path verified via clean-room smoke test.\n"
    )
    atomic_write_text(target, template)
    return {"status": "ok", "created": True, "path": str(target.relative_to(repo))}


def _audit_doc_claims(
    repo: Path,
    doc: Path,
    actual_versions: Set[str],
    code_corpus: str,
    flags: Set[str],
) -> List[Dict[str, Any]]:
    rel = str(doc.relative_to(repo))
    text = doc.read_text(encoding="utf-8", errors="ignore")
    issues = _check_markdown_links(repo, doc, text)

    for match in FLAG_REF_RE.finditer(text):
        flag = match.group(1)
        if flag in flags:
            continue
        if flag == "--help":
            # Many CLI frameworks synthesize help. Do not execute the target to find out.
            issues.append({
                "rule": "check-generated-help", "severity": "low", "file": rel,
                "line": text.count("\n", 0, match.start()) + 1,
                "message": "The source has no literal --help option. The framework may generate it.",
                "remediation": "Confirm the documented command in a clean installation.",
            })
            continue
        issues.append({
            "rule": "unverified-cli-flag",
            "severity": "high",
            "file": rel,
            "line": text.count("\n", 0, match.start()) + 1,
            "message": f"Documented flag `{flag}` in `{rel}` was not found in repository code.",
            "remediation": "Verify flag spelling against CLI/installer source or remove stale documentation.",
        })

    if actual_versions:
        issues.extend(_check_version_claims(rel, text, actual_versions))

    low = text.lower()
    for phrase in AI_SLOP_PHRASES:
        if phrase in low:
            issues.append({
                "rule": "anti-slop-copy",
                "severity": "low",
                "file": rel,
                "line": 1,
                "message": f"Generic AI marketing phrase `{phrase}` found in `{rel}`.",
                "remediation": "Replace hype with concrete, verifiable user outcomes and measurements.",
            })

    if rel.endswith("product-marketing.md"):
        for em in ANALYTICS_EVENT_RE.finditer(text):
            ev = em.group(1)
            if ev not in code_corpus:
                issues.append({
                    "rule": "uninstrumented-analytics-event",
                    "severity": "medium",
                    "file": rel,
                    "line": text.count("\n", 0, em.start()) + 1,
                    "message": f"Declared analytics event `{ev}` is not instrumented in source code.",
                    "remediation": "Emit the event in code or remove it from `.agents/product-marketing.md`.",
                })
    return issues


def _check_version_claims(rel: str, text: str, actual_versions: Set[str]) -> List[Dict[str, Any]]:
    issues: List[Dict[str, Any]] = []
    ignore_ctx = ("python", "node", "agy", "claude", "cursor", "codex", "mcp", "spec", "schema")
    for line_no, line_txt in enumerate(text.splitlines(), start=1):
        if "version" not in line_txt.lower() or line_txt.lstrip().startswith(">"):
            continue
        for vm in SEMVER_MENTION_RE.finditer(line_txt):
            ver = vm.group(1)
            ctx = line_txt[max(0, vm.start() - 25) : vm.end()].lower()
            if ver not in actual_versions and not any(k in ctx for k in ignore_ctx):
                issues.append({
                    "rule": "version-claim-drift",
                    "severity": "medium",
                    "file": rel,
                    "line": line_no,
                    "message": f"Version `{ver}` claimed in `{rel}` differs from manifest version(s) {sorted(actual_versions)}.",
                    "remediation": "Run `anvil ship version_sync` or update doc version references.",
                })
    return issues


def _check_readme_basics(repo: Path) -> List[Dict[str, Any]]:
    readme = repo / "README.md"
    if not readme.is_file():
        return [{"rule": "missing-readme", "severity": "high", "file": "README.md", "line": 1, "message": "Missing `README.md`.", "remediation": "Add README with quickstart."}]
    if "```" not in readme.read_text(encoding="utf-8", errors="ignore"):
        return [{"rule": "readme-missing-quickstart", "severity": "medium", "file": "README.md", "line": 1, "message": "`README.md` has no fenced install/quickstart block.", "remediation": "Add 1-command install snippet."}]
    return []


def _summarize_market(repo: Path, docs: List[Path], findings: List[Dict[str, Any]]) -> Dict[str, Any]:
    high = sum(1 for f in findings if f["severity"] == "high")
    med = sum(1 for f in findings if f["severity"] == "medium")
    status = "fail" if high > 0 else ("warn" if med > 0 else "pass")
    head = git_head_sha(repo)
    summary = f"Market code-truth audit {status.upper()}: {len(docs)} doc(s) verified, {high} high, {med} medium findings."
    return {
        "status": status, "head_sha": head, "docs_checked": [str(d.relative_to(repo)) for d in docs],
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
    code_corpus, flags = _collect_code_corpus(repo)
    docs = [repo / rel for rel in ("README.md", ".agents/product-marketing.md", "llms.txt") if (repo / rel).is_file()]
    findings = _check_readme_basics(repo) + _audit_html_seo(repo)
    for doc in docs:
        findings.extend(_audit_doc_claims(repo, doc, actual_versions, code_corpus, flags))
    payload = _summarize_market(repo, docs, findings)
    if record_receipt:
        payload["receipt_digest"] = StateDB(data_dir).record_receipt(repo, "market", payload["status"], payload["summary"], payload, head_sha=payload["head_sha"])["digest"]
    return payload
