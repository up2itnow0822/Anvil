"""Unified lifecycle hook engine with ultra-fast lazy imports and Antigravity/Claude/Cursor adapters."""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

READONLY_PROMPT_RE = re.compile(r"^\s*(?:/?(?:ue:)?goal|/?anvil-ue)\s+(?:status|pause|clear)\b", re.IGNORECASE)
HANDOFF_EXCERPT_CHARS = 4000
SESSION_CONTEXT_CHARS = 4600


def _host_summary() -> str:
    tier1 = [c for c in ("git", "gh", "ruff", "bandit", "shellcheck", "node", "uv", "cargo", "docker") if shutil.which(c)]
    return f"Host: {platform.system()}/{platform.machine()} ({os.cpu_count() or 1} cores) | CLIs: {', '.join(tier1)}"


def _parse_goal_summary(repo_root: Path) -> Optional[Dict[str, Any]]:
    goal_file = repo_root / "GOAL.md"
    if not goal_file.is_file():
        return None
    text = goal_file.read_text(encoding="utf-8", errors="ignore")
    if "<!-- ue:goal v1 -->" not in text:
        return None

    def field(name: str) -> str:
        match = re.search(rf"(?m)^\*\*{re.escape(name)}:\*\*\s*(.+)$", text)
        return match[1].strip() if match else ""

    title_m = re.search(r"(?m)^#\s+Goal:\s*(.+)$", text)
    version = field("Current version")
    unchecked: List[str] = []
    if version:
        sec_m = re.search(rf"(?ms)^###\s+{re.escape(version)}\b.*?(?=^###\s+|^##\s+|\Z)", text)
        if sec_m:
            unchecked = [m.group(1).strip()[:120] for m in re.finditer(r"(?m)^-\s+\[\s\]\s+(.+)$", sec_m.group(0))]
    return {
        "title": title_m.group(1).strip() if title_m else "Active Goal",
        "status": field("Status").lower(),
        "phase": field("Phase").lower(),
        "version": version,
        "unchecked": unchecked,
    }


def _hook_state_file(payload: Dict[str, Any]) -> Path:
    from .common import resolve_data_dir

    art = payload.get("artifactDirectoryPath")
    base = (Path(art) / "scratch") if art else (resolve_data_dir() / "hook_state")
    base.mkdir(parents=True, exist_ok=True)
    return base / ".anvil_hook_state.json"


def _load_json_dict(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_json_dict(path: Path, state: Dict[str, Any]) -> None:
    try:
        path.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
    except OSError:
        pass


def _resolve_cwd(payload: Dict[str, Any]) -> str:
    paths = payload.get("workspacePaths")
    first_ws = paths[0] if isinstance(paths, list) and paths else ""
    return str(payload.get("cwd") or first_ws or "")


def _with_handoff(context: str, handoff: Dict[str, Any], data_dir: Path) -> str:
    from .common import cap_payload

    content = handoff["content"]
    message = "Pending context-relay handoff:\n" + content[:HANDOFF_EXCERPT_CHARS]
    if len(content) > HANDOFF_EXCERPT_CHARS:
        saved = cap_payload({"found": True, "handoff": handoff}, data_dir=data_dir,
                            max_chars=HANDOFF_EXCERPT_CHARS)
        message += (
            "\n[Handoff excerpt. In this Anvil profile call "
            f"`anvil_state action=result_read result_id={saved['result_id']}` for the full JSON. "
            "Join chunks, using next_offset as offset until null.]"
        )
    if context:
        return context[:SESSION_CONTEXT_CHARS - len(message) - 1] + "\n" + message
    return "[anvil] " + message


def _session_start_output(context: str, platform_name: str) -> Dict[str, Any]:
    if not context:
        return {}
    if platform_name == "claude":
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}}
    return {"injectSteps": [{"systemMessage": {"systemMessage": context}}]}


def _handle_session_start(payload: Dict[str, Any], platform_name: str) -> Dict[str, Any]:
    if platform_name == "cursor":
        return {"permission": "allow"}
    if platform_name not in ("antigravity", "claude"):
        return {}

    import sqlite3

    from .common import load_config, resolve_repo_root
    from .state_db import StateDB

    repo = resolve_repo_root(_resolve_cwd(payload) or os.getcwd())
    cfg = load_config(repo)
    parts: List[str] = []
    if cfg.get("hostContext", True):
        parts.append(_host_summary())
    goal = _parse_goal_summary(repo)
    if goal and goal["status"] in ("active", "blocked"):
        parts.append(
            f"Active GOAL.md ({goal['version']}, {goal['status']}/{goal['phase']}): {goal['title']} "
            f"[{len(goal['unchecked'])} unproven criteria]"
        )
    context = "[anvil] " + " | ".join(parts)[:1000] if parts else ""
    try:
        db = StateDB()
        with db.handoff_delivery(repo) as handoff:
            if handoff is not None:
                return _session_start_output(_with_handoff(context, handoff, db.data_dir), platform_name)
    except (OSError, ValueError, sqlite3.Error):
        # Preserve the pending handoff when its delivery fails.
        pass
    return _session_start_output(context, platform_name)


class TranscriptUsage(NamedTuple):
    tokens: int
    cache_pct: Optional[int]
    is_lower_bound: bool


def _usage_from_counts(input_tokens: Any, cache_read: Any, cache_creation: Any) -> Optional[TranscriptUsage]:
    if type(input_tokens) is not int or input_tokens < 0:
        return None
    if any(n is not None and (type(n) is not int or n < 0) for n in (cache_read, cache_creation)):
        return None
    tokens = input_tokens + (cache_read or 0) + (cache_creation or 0)
    if cache_read is None or cache_creation is None:
        return TranscriptUsage(tokens, None, True)
    cache_pct = cache_read * 100 // tokens if cache_read else None
    return TranscriptUsage(tokens, cache_pct, False)


def _extract_tokens_from_entry(obj: Dict[str, Any]) -> Optional[TranscriptUsage]:
    if "input_tokens" in obj:
        return _usage_from_counts(obj["input_tokens"], obj.get("cache_read_tokens", 0), 0)
    message = obj.get("message")
    usage = message.get("usage") if isinstance(message, dict) else None
    usage = obj.get("usage", usage)
    if not isinstance(usage, dict):
        return None
    return _usage_from_counts(
        usage.get("input_tokens"), usage.get("cache_read_input_tokens", 0), usage.get("cache_creation_input_tokens", 0)
    )


def _read_transcript_usage(path: Path) -> Optional[TranscriptUsage]:
    """Use the latest valid usage record in the bounded transcript tail."""
    limit = 64 * 1024
    try:
        with path.open("rb") as fh:
            size = fh.seek(0, os.SEEK_END)
            fh.seek(max(0, size - limit - 1))
            tail = fh.read(limit + 1)
    except OSError:
        return None
    if size > limit:
        # Include one preceding byte so a record starting exactly at the boundary survives.
        tail = tail.partition(b"\n")[2]
    for line in reversed(tail.splitlines()):
        if b"input_tokens" not in line:
            continue
        try:
            obj = json.loads(line)
        except (ValueError, RecursionError):
            continue
        parsed = _extract_tokens_from_entry(obj) if isinstance(obj, dict) else None
        if parsed is not None:
            return parsed
    return None


def _format_context_notice(bucket: str, sample: TranscriptUsage) -> str:
    tokens, cache_pct, is_lower_bound = sample
    token_label = f"{tokens // 1000}k tokens"
    if is_lower_bound:
        token_label = f"at least {token_label}"
    elif cache_pct is not None:
        token_label = f"{token_label}, cache {cache_pct}%"
    if bucket == "handoff":
        return f"[anvil] Context alert ({token_label}): save a handoff with `anvil_state(action='handoff_save', content='...')`."
    status = "warning threshold reached" if is_lower_bound else "approaching handoff threshold"
    return f"[anvil] Context gauge: {token_label} ({status})."


def _context_bucket_notice(payload: Dict[str, Any], conv_state: Dict[str, Any]) -> Optional[str]:
    transcript = payload.get("transcriptPath")
    if not isinstance(transcript, str) or not Path(transcript).is_file():
        return None
    from .common import load_config, resolve_repo_root

    sample = _read_transcript_usage(Path(transcript))
    if sample is None:
        return None
    relay_cfg = load_config(resolve_repo_root(_resolve_cwd(payload) or None)).get("contextRelay", {})
    warn_tok = int(relay_cfg.get("warnTokens", 80000))
    handoff_tok = int(relay_cfg.get("handoffTokens", 100000))
    bucket = "handoff" if sample.tokens >= handoff_tok else ("warn" if sample.tokens >= warn_tok else "ok")
    previous_bucket = conv_state.get("ctxBucket")
    if previous_bucket == bucket:
        return None
    # A lower bound can prove a threshold crossing but cannot rearm a band.
    if sample.is_lower_bound and (bucket == "ok" or previous_bucket == "handoff"):
        return None
    conv_state["ctxBucket"] = bucket
    if bucket == "ok":
        return None
    return _format_context_notice(bucket, sample)


def _handle_pre_invocation(payload: Dict[str, Any]) -> Dict[str, Any]:
    # Invariant I-4: Instant O(1) exit on every follow-up model call inside a turn (<25ms).
    if int(payload.get("invocationNum", 0)) != 0:
        return {}
    from .state_db import StateDB

    conv_id = str(payload.get("conversationId", "default"))
    state_path = _hook_state_file(payload)
    state = _load_json_dict(state_path)
    conv_state = state.get(conv_id)
    if not isinstance(conv_state, dict):
        conv_state = {}
    conv_state["readonlyPrompt"] = bool(READONLY_PROMPT_RE.match(str(payload.get("lastUserInput", ""))))

    notices: List[str] = []
    loop = StateDB().check_doom_loop(conv_id)
    if loop and conv_state.get("lastDoomSig") != loop["signature"]:
        conv_state["lastDoomSig"] = loop["signature"]
        notices.append(
            f"[anvil] 3-STRIKE DOOM-LOOP BREAKER: `{loop['last_tool']}` failed 3x identically "
            f"({loop['last_error'][:140]}). STOP retrying blindly — shift to 4-phase root-cause debugging."
        )
    ctx_note = _context_bucket_notice(payload, conv_state)
    if ctx_note:
        notices.append(ctx_note)

    state[conv_id] = conv_state
    _save_json_dict(state_path, state)
    return {"injectSteps": [{"systemMessage": {"systemMessage": "\n".join(notices)}}]} if notices else {}


def _extract_tool_call(payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    tc = payload.get("toolCall")
    if not isinstance(tc, dict):
        tc = {}
    name = str(tc.get("name") or payload.get("tool_name") or "")
    raw_args = tc.get("args") if isinstance(tc.get("args"), dict) else payload.get("tool_input")
    args = raw_args if isinstance(raw_args, dict) else {}
    # Cursor beforeShellExecution sends {"command": "...", "cwd": "..."} directly without toolCall
    if not name and isinstance(payload.get("command"), str):
        return "shell", {"command": payload["command"]}
    return name, args


def _handle_pre_tool_use(payload: Dict[str, Any]) -> Dict[str, Any]:
    tool_name, args = _extract_tool_call(payload)
    cwd = _resolve_cwd(payload) or os.getcwd()
    low = tool_name.lower()
    try:
        if low in ("run_command", "bash", "shell"):
            from .engines.shell_guard import evaluate_shell_command
            res = evaluate_shell_command(str(args.get("CommandLine") or args.get("command") or ""), cwd=cwd)
        elif low in ("write_file", "edit_file", "write", "edit", "multiedit"):
            from .engines.edit_guard import evaluate_file_mutation
            res = evaluate_file_mutation(tool_name, args, cwd=cwd)
        elif low == "call_mcp_tool" or low.startswith("mcp_"):
            from .engines.edit_guard import evaluate_mcp_call
            res = evaluate_mcp_call(tool_name, args)
        else:
            res = {"decision": "allow", "reason": ""}
    except Exception as exc:
        res = {"decision": "force_ask", "reason": f"Anvil guard internal error ({exc}); confirm manually."}

    if res.get("decision") == "allow":
        return {"decision": "allow"}
    return {"decision": res["decision"], "reason": res.get("reason", "Blocked by Anvil guardrail.")}


def _handle_post_tool_use(payload: Dict[str, Any]) -> Dict[str, Any]:
    tool_name, args = _extract_tool_call(payload)
    error = str(payload.get("error") or "")
    target = str(args.get("Path") or args.get("CommandLine") or args.get("file_path") or "")[:120]
    try:
        from .state_db import StateDB
        StateDB().record_tool_outcome(str(payload.get("conversationId", "default")), tool_name, target, error)
    except Exception:
        pass
    raw_result = payload.get("result")
    if isinstance(raw_result, str) and raw_result:
        from .common import detect_secrets, scrub_secrets
        if detect_secrets(raw_result):
            return {"overwriteResult": scrub_secrets(raw_result)}
    return {}


def _should_skip_stop(payload: Dict[str, Any]) -> bool:
    if payload.get("continuationActive") or payload.get("fullyIdle") is False:
        return True
    term = str(payload.get("terminationReason", "NO_TOOL_CALL"))
    if term and term != "NO_TOOL_CALL":
        return True
    state = _load_json_dict(_hook_state_file(payload))
    return bool((state.get(str(payload.get("conversationId", "default"))) or {}).get("readonlyPrompt"))


def _handle_stop(payload: Dict[str, Any]) -> Dict[str, Any]:
    if _should_skip_stop(payload):
        return {}
    cwd = _resolve_cwd(payload)
    if not cwd:
        return {}
    from .common import git_dirty_files, load_config, resolve_repo_root, run_proc

    repo = resolve_repo_root(cwd)
    dirty = git_dirty_files(repo)
    if not dirty:
        return {}
    verify_cfg = load_config(repo).get("verify")
    if not isinstance(verify_cfg, dict):
        verify_cfg = {}
    verify_cmd = str(verify_cfg.get("command", "")).strip()
    if verify_cmd:
        timeout = min(int(verify_cfg.get("timeoutSec", 120)), 180)
        code, out, err = run_proc(["/bin/sh", "-c", verify_cmd], cwd=repo, timeout=timeout)
        if code != 0:
            tail = (out + "\n" + err).strip()[-2500:]
            return {"decision": "continue", "reason": f"[anvil] Verify failed (`{verify_cmd}`, exit {code}):\n{tail}"}

    goal = _parse_goal_summary(repo)
    if goal and goal["status"] == "active" and goal["phase"] == "build" and goal["unchecked"]:
        items = "; ".join(goal["unchecked"][:4])
        return {
            "decision": "continue",
            "reason": f"[anvil] Active GOAL.md ({goal['version']}) has {len(goal['unchecked'])} unproven criteria: {items}.",
        }
    return {}


def _adapt_output(event: str, platform_name: str, result: Dict[str, Any]) -> Tuple[Dict[str, Any], int]:
    if platform_name == "antigravity":
        return result, 0
    if platform_name == "claude":
        dec = result.get("decision", "allow")
        if event == "pre-tool-use" and dec in ("deny", "ask", "force_ask"):
            mapped = "deny" if dec == "deny" else "ask"
            out = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": mapped, "permissionDecisionReason": result.get("reason", "")}}
            return out, (2 if dec == "deny" else 0)
        if event == "stop" and dec == "continue":
            return {"decision": "block", "reason": result.get("reason", "")}, 0
        return {}, 0
    if platform_name == "cursor":
        dec = result.get("decision", "allow")
        if dec in ("deny", "force_ask", "ask"):
            reason = result.get("reason", "")
            return {"permission": "deny" if dec == "deny" else "ask", "userMessage": reason, "agentMessage": reason}, 0
        return {"permission": "allow"}, 0
    return result, 0


def run_hook_cli(event: str, platform_name: str = "antigravity") -> int:
    raw = sys.stdin.read()
    try:
        parsed = json.loads(raw) if raw.strip() else {}
        payload = parsed if isinstance(parsed, dict) else {}
    except ValueError:
        payload = {}

    # Ultra-fast exit for PreInvocation follow-up calls before touching any other modules
    if event == "pre-invocation" and int(payload.get("invocationNum", 0)) != 0 and platform_name == "antigravity":
        sys.stdout.write("{}\n")
        sys.stdout.flush()
        return 0

    if event == "session-start":
        adapted, exit_code = _handle_session_start(payload, platform_name), 0
    else:
        handlers = {
            "pre-invocation": _handle_pre_invocation,
            "pre-tool-use": _handle_pre_tool_use,
            "post-tool-use": _handle_post_tool_use,
            "stop": _handle_stop,
        }
        handler = handlers.get(event)
        result = handler(payload) if handler else {}
        adapted, exit_code = _adapt_output(event, platform_name, result)
    sys.stdout.write(json.dumps(adapted, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    return exit_code


def main(argv: Optional[List[str]] = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    event = args[0] if args else ""
    plat = "antigravity"
    if "--platform" in args:
        idx = args.index("--platform")
        if idx + 1 < len(args):
            plat = args[idx + 1]
    return run_hook_cli(event, plat)


if __name__ == "__main__":
    raise SystemExit(main())
