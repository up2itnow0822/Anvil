"""Release engineering engine: preflight, semver sync, changelog, clean-room smoke, rollback check."""
from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..common import IGNORE_DIRS, _load_json_safe, git_branch, git_head_sha, resolve_repo_root, run_proc, timeout_result
from ..state_db import StateDB
from .changelog import build_changelog as _build_changelog
from .committed_source import committed_head, has_git_source, materialize_tree, tree_entries, tree_identity
from .review_scope import review_scope
from .uat_ledger import latest_product_receipt
from .uat_storage import LedgerError, ledger_lock
from .version_sync import sync_versions as _sync_versions


def _version_check(result: dict) -> Dict[str, Any]:
    detail = "No static release versions declared"
    if result.get("error"):
        detail = result["error"]
    elif result["versions"]:
        label = "Synced" if result["in_sync"] else "Mismatched"
        detail = f"{label} versions: {result['versions']}"
    return {"name": "semver_sync", "pass": result["in_sync"], "detail": detail}


_UNITTEST_SMOKE = """\
import sys
import unittest

class SmokeResult(unittest.TextTestResult):
    exercised = False

    def addSuccess(self, test):
        self.exercised = True
        super().addSuccess(test)

    def addSubTest(self, test, subtest, err):
        if err is None:
            self.exercised = True
        super().addSubTest(test, subtest, err)

class SmokeRunner(unittest.TextTestRunner):
    resultclass = SmokeResult

result = unittest.main(module=None, argv=["unittest", "discover", "-s", "tests"],
                       testRunner=SmokeRunner, exit=False).result
if not result.wasSuccessful():
    sys.exit(1)
if not (result.exercised or result.expectedFailures):
    sys.exit("Automatic unittest smoke exercised zero non-skipped tests. Add a test that runs or pass smoke_command explicitly.")
"""


def _default_smoke_cmd(dest: Path) -> Optional[List[str]]:
    installer = dest / "scripts" / "install.sh"
    manifest = dest / ".antigravity-plugin" / "plugin.json"
    if installer.is_file() and _load_json_safe(manifest).get("name") == "anvil":
        return ["/bin/sh", "scripts/install.sh", "--install", "--doctor", "--target", "antigravity"]
    python_project = (dest / "pyproject.toml").is_file()
    if not python_project and (dest / "package.json").is_file():
        return ["npm", "test"]
    if python_project or (dest / "tests").is_dir():
        return ["python3", "-c", _UNITTEST_SMOKE]
    return None


def _clean_room_smoke(repo: Path, smoke_command: Optional[List[str]] = None, timeout: int = 45) -> Dict[str, Any]:
    scope: Dict[str, Any] = {}
    try:
        with tempfile.TemporaryDirectory(prefix="anvil-cleanroom-") as temp:
            staging = Path(temp)
            dest = staging / "app"
            if has_git_source(repo):
                scope.update(source_scope="git_head", summary="Uses committed Git HEAD only. Worktree edits are excluded.")
                head = committed_head(repo)
                scope["head_sha"] = head
                tree, algorithm = tree_identity(repo, head)
                scope.update(tree_sha=tree, object_format=algorithm)
                materialize_tree(repo, dest, tree_entries(repo, tree), algorithm)
            else:
                scope.update(source_scope="directory", summary="Uses a disposable copy of the supplied directory.")
                shutil.copytree(repo, dest, ignore=shutil.ignore_patterns(*IGNORE_DIRS, "uat"))
            return {**scope, **_run_smoke(dest, smoke_command, timeout)}
    except subprocess.CalledProcessError:
        error = "Git could not prepare committed HEAD. Make an initial commit if needed and check local Git objects."
    except subprocess.TimeoutExpired:
        error = "Git timed out preparing the committed tree. Check the local repository before retrying."
    except UnicodeError:
        error = "Clean-room smoke requires UTF-8 Git paths and text command output."
    except (OSError, ValueError) as exc:
        error = str(exc)
    return {**scope, "status": "error", "error": error}


def _smoke_process(cmd: List[str], dest: Path, env: Dict[str, str], timeout: int) -> tuple[int, str, str]:
    if os.name != "posix":
        return run_proc(cmd, cwd=dest, env=env, timeout=timeout, stdin_text="")
    try:
        with subprocess.Popen(cmd, cwd=dest, env=env, start_new_session=True, stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            try:
                out, err = process.communicate(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                # Stop the isolated runner's workers before its temporary files disappear.
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                return timeout_result(exc, timeout)
            return process.returncode, out, err
    except OSError as exc:
        return 127, "", str(exc)


def _run_smoke(dest: Path, smoke_command: Optional[List[str]], timeout: int) -> Dict[str, Any]:
    cmd = smoke_command or _default_smoke_cmd(dest)
    if not cmd:
        return {"status": "fail", "error": "No default smoke command detected. Pass smoke_command explicitly."}
    iso_home = dest.parent / "home"
    iso_home.mkdir()
    clean_env = {
        "HOME": str(iso_home), "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "TERM": "dumb", "ANVIL_DATA_DIR": str(dest.parent / "data"),
    }
    t0 = time.monotonic()
    code, out, err = _smoke_process(cmd, dest, clean_env, timeout)
    return {
        "status": "pass" if code == 0 else "fail", "command": cmd, "exit_code": code,
        "duration_ms": int((time.monotonic() - t0) * 1000), "stdout_tail": out[-1200:], "stderr_tail": err[-800:],
    }


def _latest_valid_uat_receipt(repo: Path, db: StateDB, head: str) -> Optional[Dict[str, Any]]:
    with ledger_lock(repo), db._connect() as conn:
        rows = conn.execute(
            "SELECT status, digest, head_sha, payload_json FROM receipts "
            "WHERE repo_root = ? AND stage = 'uat' ORDER BY created_at DESC, id DESC",
            (str(repo),),
        )
        return latest_product_receipt(repo, head, rows)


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
    try:
        receipts["uat"] = _latest_valid_uat_receipt(repo, db, head)
        uat_gate = _receipt_check("uat", receipts, head)
    except (LedgerError, OSError) as exc:
        uat_gate = {"name": "head_receipt_uat", "pass": False, "detail": str(exc)}
    versions = _sync_versions(repo)
    has_docs = all(((repo / "README.md").is_file(), (repo / "LICENSE").is_file() or (repo / "LICENSE.md").is_file(), (repo / "CHANGELOG.md").is_file()))
    checks = [
        _git_check(repo, head, require_clean_git),
        _version_check(versions),
        _receipt_check("quality", receipts, head),
        _receipt_check("security", receipts, head),
        uat_gate,
        {"name": "release_docs", "pass": has_docs, "detail": f"README+LICENSE+CHANGELOG present={has_docs}"},
    ]
    status = "pass" if all(c["pass"] for c in checks) else "fail"
    summary = (f"Ship preflight {status.upper()}: {sum(1 for c in checks if c['pass'])}/{len(checks)} "
               f"local gates passed on HEAD {head[:10]}. Independent clearance was not evaluated.")
    payload = {
        "status": status, "head_sha": head, "branch": git_branch(repo), "versions": versions["versions"],
        "checks": checks, "external_clearance": "not_evaluated", "summary": summary,
    }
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
    if kwargs.get("export_source") and act != "review_scope":
        return {"status": "error", "error": "export_source requires the review_scope action."}
    dispatch = {
        "review_scope": lambda: review_scope(repo, data_dir, kwargs.get("export_source", False)),
        "preflight": lambda: _preflight(repo, data_dir, require_clean_git=bool(kwargs.get("require_clean_git", True))),
        "version_sync": lambda: _sync_versions(repo, kwargs.get("version")),
        "changelog": lambda: _build_changelog(repo, kwargs.get("since")),
        "clean_room_smoke": lambda: _clean_room_smoke(repo, [str(c) for c in kwargs["smoke_command"]] if kwargs.get("smoke_command") else None, int(kwargs.get("timeout", 45))),
    }
    fn = dispatch.get(act)
    return fn() if fn else {"status": "error", "error": f"Unknown ship action: {action}"}
