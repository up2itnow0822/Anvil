"""Git and GitHub CLI (`gh`) deterministic safety and merge-hygiene checks."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..common import run_proc

BANNED_PUSH_LONG = frozenset({"--force", "--force-with-lease", "--force-if-includes", "--mirror", "--prune", "--delete"})
BANNED_MERGE_FLAGS = ("--squash", "-s", "--rebase", "-r", "--delete-branch", "-d", "--admin")
BAD_CI_STATES = frozenset({"FAILURE", "FAILED", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "PENDING", "IN_PROGRESS", "QUEUED", "EXPECTED"})


def _bin_name(tok: str) -> str:
    return os.path.basename(tok).lower()


def _extract_flag_value(args: Sequence[str], flag: str) -> str:
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return args[i + 1]
        if a.startswith(flag + "="):
            return a.split("=", 1)[1]
    return ""


def _check_push_flags(args: List[str]) -> Optional[Dict[str, str]]:
    for a in args:
        if a in BANNED_PUSH_LONG or a.startswith("--force-with-lease="):
            return {"decision": "deny", "reason": f"Blocked destructive `git push {a}`."}
        if a.startswith("-") and not a.startswith("--") and ("f" in a[1:] or "d" in a[1:]):
            return {"decision": "deny", "reason": f"Blocked destructive short flag `{a}` in `git push`."}
        if a.startswith(("+", ":")) or "*" in a:
            return {"decision": "deny", "reason": f"Blocked force/delete/wildcard refspec `{a}` in `git push`."}
    return None


def _current_branch(cwd: Path) -> str:
    code, out, _ = run_proc(["git", "symbolic-ref", "--short", "HEAD"], cwd=cwd, timeout=3)
    if code == 0 and out.strip():
        return out.strip()
    code, out, _ = run_proc(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=cwd, timeout=3)
    return out.strip() if code == 0 else ""


def _check_push_protected(args: List[str], cfg: Dict[str, Any], cwd: Path) -> Optional[Dict[str, str]]:
    if cfg.get("allowMainPush", False):
        return None
    if "--all" in args or "--branches" in args:
        return {"decision": "deny", "reason": "Blocked `git push --all/--branches` (may push protected branches directly)."}
    protected = set(cfg.get("protectedBranches", ["main", "master"]))
    cur_branch = _current_branch(cwd)
    pos = [a for a in args if not a.startswith("-")]
    if len(pos) <= 1 and cur_branch in protected:
        return {"decision": "deny", "reason": f"Blocked direct push while on protected branch `{cur_branch}`."}
    for tok in pos[1:]:
        dst = tok.split(":")[-1].replace("refs/heads/", "")
        eff = cur_branch if dst in ("HEAD", "") else dst
        if eff in protected:
            return {"decision": "deny", "reason": f"Blocked direct push to protected branch `{eff}`."}
    return None


def _check_git_destructive_sub(sub: str, args: List[str]) -> Optional[Dict[str, str]]:
    checks = (
        (sub == "reset" and "--hard" in args, "`git reset --hard` discards uncommitted work permanently."),
        (sub == "clean" and any(a.startswith("-") and "f" in a for a in args), "`git clean -f` deletes untracked files permanently."),
        (sub == "branch" and "-D" in args, "`git branch -D` force-deletes a local branch."),
        (sub == "stash" and bool(args) and args[0] in ("drop", "clear"), "`git stash drop/clear` permanently drops stashed changes."),
        (sub in ("checkout", "switch", "restore") and bool({"-f", "--force", "."} & set(args)), f"Destructive `git {sub}` overwrites working tree changes."),
    )
    for hit, reason in checks:
        if hit:
            return {"decision": "force_ask", "reason": reason}
    return None


def check_git_rules(cmd: List[str], cfg: Dict[str, Any], cwd: Path) -> Optional[Dict[str, str]]:
    if _bin_name(cmd[0]) != "git" or len(cmd) < 2:
        return None
    idx = 1
    while idx < len(cmd) and cmd[idx].startswith("-"):
        idx += 2 if cmd[idx] in ("-C", "-c", "--git-dir", "--work-tree") else 1
    if idx >= len(cmd):
        return None
    sub, args = cmd[idx], cmd[idx + 1 :]
    if sub == "push":
        return _check_push_flags(args) or _check_push_protected(args, cfg, cwd)
    return _check_git_destructive_sub(sub, args)


def _check_pr_checks(checks: List[Dict[str, Any]], cfg: Dict[str, Any]) -> Optional[Dict[str, str]]:
    if not checks and not cfg.get("allowNoChecks", False):
        return {"decision": "deny", "reason": "Blocked `gh pr merge`: no CI checks reported."}
    for chk in checks:
        state = str(chk.get("conclusion") or chk.get("state") or chk.get("status") or "").upper()
        if state in BAD_CI_STATES:
            return {"decision": "deny", "reason": f"Blocked `gh pr merge`: check `{chk.get('name') or 'ci'}` is `{state}`."}
    return None


def _verify_live_pr_ready(pr_ref: Optional[str], expected_head: str, cwd: Path, cfg: Dict[str, Any]) -> Optional[Dict[str, str]]:
    gh_cmd = ["gh", "pr", "view"] + ([pr_ref] if pr_ref else []) + ["--json", "isDraft,headRefOid,statusCheckRollup,reviewDecision"]
    code, out, err = run_proc(gh_cmd, cwd=cwd, timeout=15)
    if code != 0:
        return {"decision": "deny", "reason": f"Blocked `gh pr merge`: could not verify live PR status ({err.strip()[:140]})."}
    try:
        pr = json.loads(out)
    except ValueError:
        return {"decision": "deny", "reason": "Blocked `gh pr merge`: unreadable PR JSON from `gh pr view`."}
    if pr.get("isDraft") or pr.get("reviewDecision") == "CHANGES_REQUESTED":
        return {"decision": "deny", "reason": "Blocked `gh pr merge`: PR is draft or has CHANGES_REQUESTED."}
    live_sha = str(pr.get("headRefOid", ""))
    if live_sha and expected_head and not live_sha.startswith(expected_head):
        return {"decision": "deny", "reason": f"Blocked `gh pr merge`: head SHA mismatch (`{expected_head}` vs `{live_sha}`)."}
    return _check_pr_checks(pr.get("statusCheckRollup") or [], cfg)


def check_gh_rules(cmd: List[str], cfg: Dict[str, Any], cwd: Path) -> Optional[Dict[str, str]]:
    if _bin_name(cmd[0]) != "gh" or len(cmd) < 2:
        return None
    if cmd[1] == "api" and any("/merge" in a for a in cmd[2:]):
        return {"decision": "deny", "reason": "Blocked PR merge through `gh api`."}
    if cmd[1] == "release" and len(cmd) >= 3 and cmd[2] in ("create", "new"):
        return {"decision": "force_ask", "reason": "Creating a GitHub Release is an external one-way door."}
    if cmd[1] != "pr" or len(cmd) < 3 or cmd[2] != "merge":
        return None
    return _check_gh_merge_args(cmd[3:], cfg, cwd)


def _check_gh_merge_args(args: List[str], cfg: Dict[str, Any], cwd: Path) -> Optional[Dict[str, str]]:
    banned = next((b for b in BANNED_MERGE_FLAGS if b in args), None)
    if banned:
        return {"decision": "deny", "reason": f"Blocked `gh pr merge {banned}`. Use `--merge --match-head-commit <SHA>`."}
    if "--merge" not in args and "-m" not in args:
        return {"decision": "deny", "reason": "Blocked `gh pr merge`: explicit `--merge` is required."}
    head_sha = _extract_flag_value(args, "--match-head-commit")
    if not head_sha:
        return {"decision": "deny", "reason": "Blocked `gh pr merge`: `--match-head-commit <SHA>` is required."}
    if os.environ.get("ANVIL_SKIP_LIVE_GH") == "1":
        return None
    pr_ref = next((a for a in args if not a.startswith("-") and a != head_sha), None)
    return _verify_live_pr_ready(pr_ref, head_sha, cwd, cfg)
