"""Release engineering engine: preflight, semver sync, changelog, clean-room smoke, rollback check."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import IGNORE_DIRS, git_branch, git_head_sha, resolve_repo_root, run_proc
from ..state_db import StateDB
from .uat_ledger import receipt_matches_ledger

SEMVER_RE = re.compile(r"^\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?(?:\+[A-Za-z0-9.-]+)?$")

MANIFEST_CANDIDATES = (
    ".antigravity-plugin/plugin.json",
    ".claude-plugin/plugin.json",
    ".cursor-plugin/plugin.json",
    "plugin.json",
    "package.json",
)


def _read_json_version(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    try:
        ver = json.loads(path.read_text(encoding="utf-8")).get("version")
        return ver if isinstance(ver, str) else None
    except (OSError, ValueError):
        return None


def _read_marketplace_version(repo: Path) -> Optional[str]:
    mp = repo / ".claude-plugin" / "marketplace.json"
    if not mp.is_file():
        return None
    try:
        plugins = json.loads(mp.read_text(encoding="utf-8")).get("plugins") or []
        ver = plugins[0].get("version") if plugins and isinstance(plugins[0], dict) else None
        return ver if isinstance(ver, str) else None
    except (OSError, ValueError):
        return None


def _read_versions(repo: Path) -> Dict[str, str]:
    versions: Dict[str, str] = {}
    for rel in MANIFEST_CANDIDATES:
        ver = _read_json_version(repo / rel)
        if ver:
            versions[rel] = ver
    mp_ver = _read_marketplace_version(repo)
    if mp_ver:
        versions[".claude-plugin/marketplace.json"] = mp_ver
    for rel, pat in (("pyproject.toml", r'(?m)^\s*version\s*=\s*"([^"]+)"'), ("server/__init__.py", r'(?m)^VERSION\s*=\s*"([^"]+)"')):
        fpath = repo / rel
        if fpath.is_file():
            m = re.search(pat, fpath.read_text(encoding="utf-8", errors="ignore"))
            if m:
                versions[rel] = m.group(1)
    return versions


def _write_marketplace_version(repo: Path, target_version: str) -> bool:
    mp = repo / ".claude-plugin" / "marketplace.json"
    if not mp.is_file():
        return False
    data = json.loads(mp.read_text(encoding="utf-8"))
    plugins = data.get("plugins") or []
    if not plugins or not isinstance(plugins[0], dict) or "version" not in plugins[0]:
        return False
    plugins[0]["version"] = target_version
    mp.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return True


def _sync_versions(repo: Path, target_version: Optional[str] = None) -> Dict[str, Any]:
    versions = _read_versions(repo)
    if not target_version:
        unique = sorted(set(versions.values()))
        return {"status": "pass" if len(unique) <= 1 else "fail", "versions": versions, "in_sync": len(unique) <= 1, "unique_versions": unique}
    if not SEMVER_RE.match(target_version):
        return {"status": "error", "error": f"Invalid SemVer: `{target_version}`"}

    updated: List[str] = []
    for rel in MANIFEST_CANDIDATES:
        fpath = repo / rel
        if fpath.is_file():
            data = json.loads(fpath.read_text(encoding="utf-8"))
            if "version" in data:
                data["version"] = target_version
                fpath.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
                updated.append(rel)
    if _write_marketplace_version(repo, target_version):
        updated.append(".claude-plugin/marketplace.json")
    init_py = repo / "server" / "__init__.py"
    if init_py.is_file():
        txt = init_py.read_text(encoding="utf-8")
        new_txt = re.sub(r'(?m)^VERSION\s*=\s*"[^"]+"', f'VERSION = "{target_version}"', txt)
        if new_txt != txt:
            init_py.write_text(new_txt, encoding="utf-8")
            updated.append("server/__init__.py")
    return {"status": "pass", "target_version": target_version, "updated": updated, "versions": _read_versions(repo)}


def _classify_commit_line(line: str) -> str:
    low = line.lower()
    if any(k in low for k in ("fix", "bug", "patch", "security")):
        return "Fixed"
    if any(k in low for k in ("feat", "add", "new", "init")):
        return "Added"
    return "Changed"


def _build_changelog(repo: Path, since_ref: Optional[str] = None) -> Dict[str, Any]:
    ref = since_ref
    if not ref:
        code, tag_out, _ = run_proc(["git", "describe", "--tags", "--abbrev=0"], cwd=repo, timeout=5)
        ref = tag_out.strip() if code == 0 and tag_out.strip() else None
    cmd = ["git", "log", "--pretty=format:%h %s", "-n", "40"] + ([f"{ref}..HEAD"] if ref else [])
    code, out, _ = run_proc(cmd, cwd=repo, timeout=8)
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()] if code == 0 else []
    buckets: Dict[str, List[str]] = {"Added": [], "Fixed": [], "Changed": []}
    for ln in lines:
        buckets[_classify_commit_line(ln)].append(f"- {ln}")
    md_parts = [f"## Unreleased ({time.strftime('%Y-%m-%d')})"]
    for heading, items in buckets.items():
        if items:
            md_parts.extend([f"\n### {heading}"] + items)
    return {"status": "ok", "since": ref or "initial", "commit_count": len(lines), "markdown": "\n".join(md_parts)}


def _default_smoke_cmd(dest: Path) -> Optional[List[str]]:
    if (dest / "scripts" / "install.sh").is_file():
        return ["/bin/sh", "scripts/install.sh", "--install", "--doctor", "--target", "antigravity"]
    if (dest / "pyproject.toml").is_file() or (dest / "tests").is_dir():
        return ["python3", "-m", "unittest", "discover", "-s", "tests"]
    if (dest / "package.json").is_file():
        return ["npm", "test"]
    return None


def _clean_room_smoke(repo: Path, smoke_command: Optional[List[str]] = None, timeout: int = 45) -> Dict[str, Any]:
    staging = Path(tempfile.mkdtemp(prefix="anvil-cleanroom-"))
    try:
        dest, iso_home = staging / "app", staging / "home"
        iso_home.mkdir(parents=True, exist_ok=True)
        shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*IGNORE_DIRS, ".git", "uat"), symlinks=False)
        cmd = smoke_command or _default_smoke_cmd(dest)
        if not cmd:
            return {"status": "fail", "error": "No default smoke command detected; pass smoke_command explicitly."}
        clean_env = {"HOME": str(iso_home), "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"), "TERM": "dumb", "ANVIL_DATA_DIR": str(staging / "data")}
        t0 = time.monotonic()
        code, out, err = run_proc(cmd, cwd=dest, timeout=timeout, env=clean_env)
        return {"status": "pass" if code == 0 else "fail", "command": cmd, "exit_code": code, "duration_ms": int((time.monotonic() - t0) * 1000), "stdout_tail": out[-1200:], "stderr_tail": err[-800:]}
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _latest_valid_uat_receipt(repo: Path, db: StateDB, head: str) -> Optional[Dict[str, Any]]:
    with db._connect() as conn:
        row = conn.execute(
            "SELECT status, digest, head_sha, payload_json FROM receipts "
            "WHERE repo_root = ? AND stage = 'uat' ORDER BY created_at DESC, id DESC LIMIT 1",
            (str(repo),),
        ).fetchone()
    if not row or row["status"] != "pass":
        return None
    ledger_digest = json.loads(row["payload_json"]).get("ledger_digest")
    return dict(row) if receipt_matches_ledger(repo, head, row["head_sha"], ledger_digest) else None


def _git_check(repo: Path, head: str, require_clean: bool) -> Dict[str, Any]:
    code, out, _ = run_proc(["git", "status", "--porcelain", "--no-renames", "-z"], cwd=repo, timeout=5)
    if head == "NO_GIT_HEAD" or code != 0:
        return {"name": "git_clean", "pass": False, "detail": "A Git commit and readable working tree are required."}
    dirty = [line[3:] for line in out.split("\0") if line]
    detail = f"{len(dirty)} uncommitted path(s): {', '.join(dirty[:5])}" if dirty else "Clean working tree"
    return {"name": "git_clean", "pass": not dirty or not require_clean, "detail": detail}


def _receipt_check(stage: str, receipts: Dict[str, Any], head: str) -> Dict[str, Any]:
    rec = receipts.get(stage)
    ok = bool(rec and (rec["status"] == "pass" or (stage != "uat" and rec["status"] == "warn")))
    detail = f"{rec['status'].upper()} ({rec['digest'][:10]})" if rec else f"Missing fresh receipt for HEAD {head[:10]}"
    return {"name": f"head_receipt_{stage}", "pass": ok, "detail": detail}


def _preflight(repo: Path, data_dir: Optional[Path], require_clean_git: bool = True) -> Dict[str, Any]:
    head = git_head_sha(repo)
    db = StateDB(data_dir)
    receipts = db.latest_receipts(repo, head)["receipts"]
    receipts["uat"] = _latest_valid_uat_receipt(repo, db, head)
    versions = _sync_versions(repo)
    has_docs = all(((repo / "README.md").is_file(), (repo / "LICENSE").is_file() or (repo / "LICENSE.md").is_file(), (repo / "CHANGELOG.md").is_file()))
    checks = [
        _git_check(repo, head, require_clean_git),
        {"name": "semver_sync", "pass": versions["in_sync"], "detail": f"Synced versions: {versions['versions']}" if versions["in_sync"] else f"Mismatched versions: {versions['versions']}"},
        _receipt_check("quality", receipts, head),
        _receipt_check("security", receipts, head),
        _receipt_check("uat", receipts, head),
        {"name": "release_docs", "pass": has_docs, "detail": f"README+LICENSE+CHANGELOG present={has_docs}"},
    ]
    status = "pass" if all(c["pass"] for c in checks) else "fail"
    summary = f"Ship preflight {status.upper()}: {sum(1 for c in checks if c['pass'])}/{len(checks)} gates passed on HEAD {head[:10]}."
    payload = {"status": status, "head_sha": head, "branch": git_branch(repo), "versions": versions["versions"], "checks": checks, "summary": summary}
    payload["receipt_digest"] = db.record_receipt(repo, "ship", status, summary, payload, head_sha=head)["digest"]
    return payload


def run_ship_tool(
    action: str,
    cwd: Optional[str] = None,
    data_dir: Optional[Path] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    repo = resolve_repo_root(cwd)
    act = (action or "preflight").strip().lower()
    dispatch = {
        "preflight": lambda: _preflight(repo, data_dir, require_clean_git=bool(kwargs.get("require_clean_git", True))),
        "version_sync": lambda: _sync_versions(repo, kwargs.get("version")),
        "changelog": lambda: _build_changelog(repo, kwargs.get("since")),
        "clean_room_smoke": lambda: _clean_room_smoke(repo, [str(c) for c in kwargs["smoke_command"]] if kwargs.get("smoke_command") else None, int(kwargs.get("timeout", 45))),
    }
    fn = dispatch.get(act)
    return fn() if fn else {"status": "error", "error": f"Unknown ship action: {action}"}
