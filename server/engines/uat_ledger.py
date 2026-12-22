"""Mechanically evidence-enforced black-box UAT ledger, HTTP/CLI capture, and EARS traceability."""
from __future__ import annotations

import http.client
import json
import os
import re
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from ..common import (
    atomic_write_text,
    git_head_sha,
    resolve_repo_root,
    run_proc,
    scrub_secrets,
    sha256_file,
    sha256_text,
)
from ..state_db import StateDB
from .uat_requirements import REQ_ID_RE, requirement_coverage
from .uat_revision import capture_revision, product_head, same_product_revision, stamped_revision


def _uat_dir(repo: Path) -> Path:
    return repo / "uat"


def _ledger_path(repo: Path) -> Path:
    return _uat_dir(repo) / "ledger.json"


def _load_ledger(repo: Path) -> Dict[str, Any]:
    lp = _ledger_path(repo)
    if not lp.is_file():
        return {}
    try:
        return json.loads(lp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_ledger(repo: Path, ledger: Dict[str, Any]) -> None:
    atomic_write_text(_ledger_path(repo), json.dumps(ledger, indent=2, sort_keys=True) + "\n")


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48] or "item"


def _init_uat(repo: Path, title: str, journeys: List[str]) -> Dict[str, Any]:
    (_uat_dir(repo) / "evidence").mkdir(parents=True, exist_ok=True)
    ledger = {
        "schema": "anvil.uat.v1",
        "title": title or repo.name,
        "head_sha": git_head_sha(repo),
        "created_at": time.time(),
        "last_fix_at": 0.0,
        "journeys": journeys or ["core-end-to-end"],
        "checks": [],
        "fixes": [],
    }
    _save_ledger(repo, ledger)
    return {"status": "ok", "ledger_path": str(_ledger_path(repo)), "head_sha": ledger["head_sha"]}


def _capture_cli(repo: Path, name: str, command: List[str], timeout: int = 30) -> Dict[str, Any]:
    if not command:
        return {"status": "error", "error": "command list is required for capture_cli"}
    ev_dir = _uat_dir(repo) / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    before = product_head(repo)
    t0 = time.monotonic()
    code, out, err = run_proc(command, cwd=repo, timeout=timeout)
    ms = int((time.monotonic() - t0) * 1000)

    ev_path = ev_dir / f"cli-{_slug(name)}-{int(time.time() * 1000)}.txt"
    content = (
        f"COMMAND: {' '.join(command)}\nEXIT_CODE: {code}\nDURATION_MS: {ms}\n"
        f"HEAD_SHA: {capture_revision(repo, before)}\n--- STDOUT ---\n{scrub_secrets(out)}\n"
        f"--- STDERR ---\n{scrub_secrets(err)}\n"
    )
    atomic_write_text(ev_path, content)
    return {
        "status": "ok",
        "exit_code": code,
        "duration_ms": ms,
        "evidence_path": ev_path.relative_to(repo).as_posix(),
        "sha256": sha256_file(ev_path),
        "stdout_preview": scrub_secrets(out)[:400],
    }


def _execute_http_req(parsed: urllib.parse.SplitResult, opts: Dict[str, Any]) -> Tuple[int, Dict[str, str], str, str]:
    path_q = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    body = opts.get("body")
    req_data = body.encode("utf-8") if isinstance(body, str) else None
    timeout = int(opts.get("timeout", 15))
    conn: Optional[http.client.HTTPConnection] = None
    try:
        cls = http.client.HTTPSConnection if parsed.scheme == "https" else http.client.HTTPConnection
        default_port = 443 if parsed.scheme == "https" else 80
        conn = cls(parsed.hostname or "localhost", parsed.port or default_port, timeout=timeout)
        conn.request(str(opts.get("method", "GET")).upper(), path_q, body=req_data, headers=opts.get("headers") or {})
        resp = conn.getresponse()
        return int(resp.status), dict(resp.getheaders()), resp.read(65536).decode("utf-8", errors="replace"), ""
    except (OSError, http.client.HTTPException) as exc:
        return 0, {}, "", str(exc)
    finally:
        if conn is not None:
            conn.close()


def _capture_http(repo: Path, name: str, url: str, opts: Dict[str, Any]) -> Dict[str, Any]:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return {"status": "error", "error": "url must be a valid http:// or https:// URL"}
    ev_dir = _uat_dir(repo) / "evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    before = product_head(repo)
    t0 = time.monotonic()
    http_status, resp_headers, resp_body, err_msg = _execute_http_req(parsed, opts)
    ms = int((time.monotonic() - t0) * 1000)

    ev_path = ev_dir / f"http-{_slug(name)}-{int(time.time() * 1000)}.json"
    record = {
        "method": str(opts.get("method", "GET")).upper(),
        "url": url,
        "http_status": http_status,
        "duration_ms": ms,
        "head_sha": capture_revision(repo, before),
        "headers": resp_headers,
        "body": scrub_secrets(resp_body),
        "error": err_msg,
    }
    atomic_write_text(ev_path, json.dumps(record, indent=2, sort_keys=True) + "\n")
    return {
        "status": "ok" if not err_msg else "error",
        "http_status": http_status,
        "duration_ms": ms,
        "evidence_path": ev_path.relative_to(repo).as_posix(),
        "sha256": sha256_file(ev_path),
        "body_preview": scrub_secrets(resp_body)[:400],
    }


def _check_pass_freshness(ledger: Dict[str, Any], check_id: str, ev_full: Path, ev_hash: str, ev_path: str) -> Optional[str]:
    last_fix = float(ledger.get("last_fix_at", 0.0))
    if last_fix > 0 and ev_full.stat().st_mtime < last_fix:
        return f"Refused: evidence `{ev_path}` predates the latest fix; capture fresh evidence."
    prior_fails = {c.get("evidence_sha256") for c in ledger.get("checks", []) if c.get("id") == check_id and c.get("outcome") == "FAIL"}
    if ev_hash in prior_fails:
        return f"Refused: check `{check_id}` cannot PASS reusing a prior FAIL evidence hash."
    return None


def _validate_evidence_file(repo: Path, ledger: Dict[str, Any], check_id: str, outcome: str, evidence_path: str) -> Tuple[Optional[str], Optional[str]]:
    if not evidence_path or Path(evidence_path).is_absolute():
        return None, "Refused: evidence_path must be a relative path inside `uat/`."
    uat_root = _uat_dir(repo).resolve()
    ev_full = (repo / evidence_path.replace("\\", "/")).resolve()
    if not str(ev_full).startswith(str(uat_root) + os.sep):
        return None, f"Refused: evidence `{evidence_path}` escapes `uat/` boundary."
    if not ev_full.is_file() or ev_full.stat().st_size == 0:
        return None, f"Refused: evidence file `{evidence_path}` is missing or empty."
    ev_hash = sha256_file(ev_full)
    if outcome == "PASS":
        err = _check_pass_freshness(ledger, check_id, ev_full, ev_hash, evidence_path)
        if err:
            return None, err
    return ev_hash, None


def _record_check(repo: Path, opts: Dict[str, Any]) -> Dict[str, Any]:
    ledger = _load_ledger(repo)
    if not ledger:
        return {"status": "error", "error": "UAT ledger not initialized. Run action='init' first."}
    outcome = str(opts.get("outcome", "FAIL")).strip().upper()
    if outcome not in ("PASS", "FAIL", "BLOCKED"):
        return {"status": "error", "error": "outcome must be PASS, FAIL, or BLOCKED"}
    check_id = str(opts.get("check_id", ""))
    ev_path = str(opts.get("evidence_path", "")).replace("\\", "/")
    ev_hash, err = _validate_evidence_file(repo, ledger, check_id, outcome, ev_path)
    if err or not ev_hash:
        return {"status": "error", "error": err or "Invalid evidence."}

    head = git_head_sha(repo)
    if outcome == "PASS":
        captured = stamped_revision(repo / ev_path)
        if captured and not same_product_revision(repo, captured, head):
            return {"status": "error", "error": "Product changed since capture. Capture fresh evidence."}

    entry = {
        "id": check_id,
        "journey": str(opts.get("journey", "default")) or "default",
        "outcome": outcome,
        "evidence_path": ev_path,
        "evidence_sha256": ev_hash,
        "summary": str(opts.get("summary", "")),
        "req_ids": opts.get("req_ids") or [],
        "head_sha": head,
        "recorded_at": time.time(),
    }
    ledger.setdefault("checks", []).append(entry)
    _save_ledger(repo, ledger)
    return {"status": "ok", "check": entry}


def _record_fix(repo: Path, check_id: str, description: str) -> Dict[str, Any]:
    ledger = _load_ledger(repo)
    if not ledger:
        return {"status": "error", "error": "UAT ledger not initialized."}
    now = time.time()
    ledger["last_fix_at"] = now
    ledger.setdefault("fixes", []).append({"check_id": check_id, "description": description, "head_sha": git_head_sha(repo), "recorded_at": now})
    _save_ledger(repo, ledger)
    return {"status": "ok", "last_fix_at": now}


def _latest_checks(ledger: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    return {c["id"]: c for c in ledger.get("checks", [])}


def _invalid_checks(repo: Path, ledger: Dict[str, Any], head: str) -> Dict[str, str]:
    invalid = {}
    revisions = {}
    for cid, check in _latest_checks(ledger).items():
        if check["outcome"] != "PASS":
            continue
        digest, error = _validate_evidence_file(repo, ledger, cid, "PASS", check["evidence_path"])
        tested = check.get("head_sha", "")
        if tested not in revisions:
            revisions[tested] = same_product_revision(repo, tested, head, ledger)
        if error or digest != check["evidence_sha256"]:
            invalid[cid] = error or "Evidence hash changed."
        elif check.get("recorded_at", 0) < ledger.get("last_fix_at", 0):
            invalid[cid] = "Check predates the last fix."
        elif not revisions[tested]:
            invalid[cid] = "Product revision changed. Capture fresh evidence."
    return invalid


def _ledger_digest(ledger: Dict[str, Any]) -> str:
    return sha256_text(json.dumps(ledger, sort_keys=True))


def latest_product_receipt(repo: Path, head: str, rows: Iterable[Any]) -> Optional[dict]:
    """A failed recheck supersedes passes for this product, including records-only commits."""
    ledger = _load_ledger(repo)
    if not ledger:
        return None
    seen = set()
    for row in rows:
        revision = row["head_sha"]
        if revision in seen:
            continue
        seen.add(revision)
        if not same_product_revision(repo, revision, head, ledger, failed=row["status"] != "pass"):
            continue
        if row["status"] != "pass":
            return None
        digest = json.loads(row["payload_json"]).get("ledger_digest")
        if digest != _ledger_digest(ledger):
            return None
        return dict(row) if _passing_ledger(repo, head, ledger) else None
    return None


def _passing_ledger(repo: Path, head: str, ledger: dict) -> bool:
    checks = _latest_checks(ledger)
    if not checks or any(c["outcome"] != "PASS" for c in checks.values()):
        return False
    invalid = _invalid_checks(repo, ledger, head)
    return not invalid and _traceability(repo, "SPEC.md", ledger, invalid, head)["status"] != "fail"


def _credit_passing_uat_reqs(
    ledger: Dict[str, Any], invalid: Dict[str, str], reqs: List[str], covered: Dict[str, List[str]],
) -> None:
    for cid, chk in _latest_checks(ledger).items():
        if chk.get("outcome") != "PASS" or cid in invalid:
            continue
        chk_reqs = set(chk.get("req_ids") or []) | set(REQ_ID_RE.findall(str(chk.get("summary", ""))))
        for r in reqs:
            if r in chk_reqs:
                covered[r].append(f"uat:{cid}")


def verify_ears_traceability(repo: Path, spec_path: str = "SPEC.md") -> Dict[str, Any]:
    """Credit exact IDs in tests or fresh, latest-PASS UAT checks."""
    ledger = _load_ledger(repo)
    return _traceability(repo, spec_path, ledger, _invalid_checks(repo, ledger, git_head_sha(repo)))


def _traceability(
    repo: Path, spec_path: str, ledger: dict, invalid: Dict[str, str], head: Optional[str] = None,
) -> Dict[str, Any]:
    try:
        covered = requirement_coverage(repo, spec_path, head)
    except (OSError, ValueError) as exc:
        return {"status": "fail", "error": str(exc), "requirements": [], "uncovered": []}
    if not covered:
        return {"status": "ok", "spec_found": covered is not None, "requirements": [], "uncovered": []}
    reqs = list(covered)
    _credit_passing_uat_reqs(ledger, invalid, reqs, covered)
    uncovered = [r for r in reqs if not covered[r]]
    return {"status": "fail" if uncovered else "pass", "spec_found": True, "requirements": reqs, "covered": covered, "uncovered": uncovered}


def _render_uat_markdown(ledger: Dict[str, Any], latest: Dict[str, Dict[str, Any]], ears: Dict[str, Any], status: str, head: str) -> str:
    passed = sum(1 for c in latest.values() if c["outcome"] == "PASS")
    lines = [
        f"# UAT Log: {ledger.get('title', 'Product')}", "",
        f"- **Status:** `{status.upper()}`",
        f"- **HEAD SHA:** `{head}`",
        f"- **Checks Passed:** {passed}/{len(latest)}",
        f"- **Fixes Applied:** {len(ledger.get('fixes', []))}", "",
        "## Checks", "",
        "| Check ID | Journey | Outcome | Evidence | SHA-256 (prefix) | Summary |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for cid, chk in sorted(latest.items()):
        lines.append(f"| `{cid}` | {chk['journey']} | **{chk['outcome']}** | `{chk['evidence_path']}` | `{chk['evidence_sha256'][:12]}` | {chk['summary']} |")
    if ears.get("requirements"):
        lines.extend(["", "## EARS Requirement Traceability", f"- Requirements: {', '.join(ears['requirements'])}", f"- Uncovered: {', '.join(ears['uncovered']) or 'None'}"])
    return "\n".join(lines) + "\n"


def _revisions(repo: Path, latest: dict, invalid: dict) -> dict:
    heads = set()
    for cid, check in latest.items():
        if cid not in invalid and check["outcome"] == "PASS":
            stamped = stamped_revision(repo / check["evidence_path"].replace("\\", "/"))
            if stamped and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", stamped):
                heads.add(stamped)
    recorded = {c["head_sha"] for c in latest.values() if c.get("head_sha")}
    return {"capture_heads": sorted(heads), "recorded_heads": sorted(recorded)}


def _record_result(repo: Path, data_dir: Optional[Path], payload: dict) -> dict:
    receipt = StateDB(data_dir).record_receipt(
        repo, "uat", payload["status"], payload["summary"], payload, head_sha=payload["head_sha"],
    )
    return dict(payload, receipt_digest=receipt["digest"])


def _rendered_checks(latest: dict, invalid: dict) -> dict:
    rendered = latest.copy()
    for cid, reason in invalid.items():
        rendered[cid] = dict(latest[cid], outcome="INVALID", summary=reason)
    return rendered


def _finalize_uat(repo: Path, data_dir: Optional[Path], *, write_log: bool = True) -> Dict[str, Any]:
    ledger = _load_ledger(repo)
    latest = _latest_checks(ledger)
    head = git_head_sha(repo)
    if not latest:
        error = "UAT ledger missing or has zero checks; Default-FAIL."
        return _record_result(repo, data_dir, {
            "status": "fail", "head_sha": head, "summary": error, "error": error,
            "log_written": False, "log_path": None,
        })

    failing = [f"{cid} ({c['outcome']})" for cid, c in latest.items() if c["outcome"] != "PASS"]
    before = product_head(repo)
    invalid = _invalid_checks(repo, ledger, head)
    ears = _traceability(repo, "SPEC.md", ledger, invalid, head)
    if before != head or product_head(repo) != head:
        failing.append("Product changed or has uncommitted changes. Commit and recheck the candidate.")
    status = "pass" if (not failing and not invalid and ears.get("status") != "fail") else "fail"

    log_path = _uat_dir(repo) / "UAT-LOG.md"
    if write_log:
        rendered = _rendered_checks(latest, invalid)
        atomic_write_text(log_path, _render_uat_markdown(ledger, rendered, ears, status, head))
    passed = sum(c["outcome"] == "PASS" for c in latest.values()) - len(invalid)
    summary = f"UAT {status.upper()}: {passed}/{len(latest)} checks passed"
    payload = {
        "status": status, "head_sha": head,
        **_revisions(repo, latest, invalid),
        "log_written": write_log, "log_path": str(log_path.relative_to(repo)) if write_log else None,
        "checks_total": len(latest), "checks_passed": passed,
        "failing": failing, "missing_evidence": list(invalid), "invalid_evidence": invalid,
        "ledger_digest": _ledger_digest(ledger), "ears": ears, "summary": summary,
    }
    return _record_result(repo, data_dir, payload)


def run_uat_tool(
    action: str,
    cwd: Optional[str] = None,
    data_dir: Optional[Path] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    repo = resolve_repo_root(cwd)
    act = (action or "status").strip().lower()
    dispatch = {
        "init": lambda: _init_uat(repo, str(kwargs.get("title", repo.name)), kwargs.get("journeys") or []),
        "capture_cli": lambda: _capture_cli(repo, str(kwargs.get("name", "cli")), [str(c) for c in (kwargs.get("command") or [])], int(kwargs.get("timeout", 30))),
        "capture_http": lambda: _capture_http(repo, str(kwargs.get("name", "http")), str(kwargs.get("url", "")), kwargs),
        "record_check": lambda: _record_check(repo, kwargs),
        "record_fix": lambda: _record_fix(repo, str(kwargs.get("check_id", "")), str(kwargs.get("description", ""))),
        "verify_ears": lambda: verify_ears_traceability(repo, str(kwargs.get("spec_path", "SPEC.md"))),
        "finalize": lambda: _finalize_uat(repo, data_dir),
        "revalidate": lambda: _finalize_uat(repo, data_dir, write_log=False),
        "status": lambda: (lambda lg: {"status": "ok", "initialized": bool(lg), "checks_recorded": len(lg.get("checks", [])), "fixes_recorded": len(lg.get("fixes", [])), "head_sha": git_head_sha(repo)})(_load_ledger(repo)),
    }
    fn = dispatch.get(act)
    return fn() if fn else {"status": "error", "error": f"Unknown UAT action: {action}"}
