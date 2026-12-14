"""Deterministic POSIX shell tokenizer and safety/rm/exfil/self-protection/stakes guard."""
from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..common import detect_secrets, load_config, resolve_repo_root
from .shell_git import check_gh_rules, check_git_rules

SHELL_INTERPRETERS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "fish", "ash"})
ONE_WAY_DEPLOY_BINS = frozenset({"vercel", "netlify", "wrangler", "fly", "flyctl", "railway", "heroku"})
PKG_PUBLISH_BINS = frozenset({"npm", "pnpm", "yarn", "cargo", "twine", "uv", "poetry", "gem"})
WRITE_BINS = frozenset({"rm", "mv", "cp", "tee", "truncate", "chmod", "chown", "ln", "dd", "install"})
NET_EXFIL_BINS = frozenset({"curl", "wget", "nc", "ncat", "netcat", "http", "xh"})
SYSTEM_PROTECTED_DIRS = frozenset({"/etc", "/usr", "/bin", "/sbin", "/var", "/System", "/Library"})

SENSITIVE_PATH_MARKERS = (
    "/.gemini/config/plugins",
    "/.gemini/config/config.json",
    "/.claude/settings.json",
    "hooks.json",
    "mcp_config.json",
)
SECRET_FILE_RE = re.compile(r"(?:~/|\$HOME/|/\.|\b)(?:\.ssh/(?:id_|authorized|config)|\.aws/credentials|\.env\b|\.netrc\b|\.npmrc\b|id_rsa|id_ed25519)", re.IGNORECASE)
CURL_UPLOAD_SECRET_RE = re.compile(r"(?:--data[^\s=]*|-d|-F|-T)\s*=?\s*@[^\s]*(?:\.ssh/|\.aws/|\.env\b|id_rsa|id_ed25519|credentials)", re.IGNORECASE)
CMD_SUB_NET_RE = re.compile(r"\$\(\s*(?:curl|wget)\b|`\s*(?:curl|wget)\b", re.IGNORECASE)
INLINE_EXFIL_NET_RE = re.compile(r"(?:urllib|requests|httpx|http\.client|socket|fetch\s*\()", re.IGNORECASE)
INLINE_EXFIL_SEC_RE = re.compile(r"(?:os\.environ|process\.env|id_rsa|id_ed25519|\.aws/credentials|\.ssh/)", re.IGNORECASE)
INLINE_WRITE_RE = re.compile(r"(?:open\([^)]*['\"][wax+]|write_text|write_bytes|writeFileSync|unlink\(|rmtree\()", re.IGNORECASE)


def split_shell_segments(command: str) -> Tuple[List[List[str]], List[str], bool]:
    """Tokenize POSIX shell command into segments separated by ; && || | &."""
    segments: List[List[str]] = []
    operators: List[str] = []
    current: List[str] = []
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=";|&<>()")
        lexer.whitespace_split = True
        tokens = list(lexer)
    except ValueError:
        return [], [], True
    for tok in tokens:
        if tok in (";", "&&", "||", "|", "&", "\n"):
            if current:
                segments.append(current)
                current = []
            operators.append(tok)
        else:
            current.append(tok)
    if current:
        segments.append(current)
    return segments, operators, False


def _strip_env_wrappers(tokens: Sequence[str]) -> List[str]:
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        is_wrap = tok in ("sudo", "env", "command", "nohup", "time")
        is_assign = "=" in tok and not tok.startswith("-") and tok.split("=", 1)[0].replace("_", "").isalnum()
        if not is_wrap and not is_assign:
            break
        idx += 1
    return list(tokens[idx:])


def _bin_name(tok: str) -> str:
    return os.path.basename(tok).lower()


def _check_pipe_pair(prev: List[str], cmd: List[str]) -> Optional[Dict[str, str]]:
    if not cmd or not prev:
        return None
    head, prev_head = _bin_name(cmd[0]), _bin_name(prev[0])
    pipe_sources = {"curl", "wget", "fetch", "printf", "echo", "base64", "python", "python3", "node"}
    if head in SHELL_INTERPRETERS and prev_head in pipe_sources:
        dec = "deny" if prev_head in {"curl", "wget", "base64"} else "force_ask"
        return {"decision": dec, "reason": f"Blocked piped shell execution (`{prev_head} ... | {head}`)."}
    if head in NET_EXFIL_BINS and SECRET_FILE_RE.search(" ".join(prev)):
        return {"decision": "deny", "reason": f"Blocked piping sensitive file into network tool `{head}`."}
    return None


def _check_pipe_and_exfil(segments: List[List[str]], operators: List[str], raw_cmd: str) -> Optional[Dict[str, str]]:
    if CMD_SUB_NET_RE.search(raw_cmd):
        return {"decision": "deny", "reason": "Blocked command substitution downloading remote code via curl/wget."}
    if CURL_UPLOAD_SECRET_RE.search(raw_cmd):
        return {"decision": "deny", "reason": "Blocked uploading sensitive credential file via curl/wget."}
    if INLINE_EXFIL_NET_RE.search(raw_cmd) and INLINE_EXFIL_SEC_RE.search(raw_cmd):
        return {"decision": "deny", "reason": "Blocked inline script combining network calls with environment/SSH/AWS secrets."}
    if re.search(r"(?:base64\s+(?:-d|--decode)|xxd\s+-r).*\|\s*(?:sh|bash|zsh|python3?|node)", raw_cmd, re.IGNORECASE):
        return {"decision": "deny", "reason": "Blocked obfuscated base64/hex decode piped into an interpreter."}
    if "|" not in operators:
        return None
    for i in range(1, len(segments)):
        hit = _check_pipe_pair(_strip_env_wrappers(segments[i - 1]), _strip_env_wrappers(segments[i]))
        if hit:
            return hit
    return None


def _is_system_or_plugin_dir(norm: str) -> Optional[str]:
    if norm in SYSTEM_PROTECTED_DIRS:
        return f"system directory `{norm}`"
    if any(m in norm for m in ("/.gemini/config/plugins", "/.gemini/config/config.json", "/.claude/settings.json")):
        return f"protected plugin/config path `{norm}`"
    return None


def _is_protected_rm_target(target: str, cwd: Path, repo_root: Path) -> Optional[str]:
    cleaned = target.rstrip("/")
    cleaned = cleaned[:-2] if cleaned.endswith("/*") else cleaned
    expanded = os.path.expandvars(os.path.expanduser(cleaned or target))
    home = Path.home().resolve()
    if expanded in ("", "/", "/*", "~", ".", "..", str(home), str(repo_root)):
        return f"critical path `{target}`"
    sys_hit = _is_system_or_plugin_dir(expanded.replace("\\", "/"))
    if sys_hit:
        return sys_hit
    try:
        resolved = (cwd / expanded).resolve() if not os.path.isabs(expanded) else Path(expanded).resolve()
    except OSError:
        return None
    if resolved in {Path("/").resolve(), home, repo_root} or resolved in repo_root.parents or resolved in home.parents:
        return f"protected path or ancestor `{resolved}`"
    return None


def _check_rm_danger(cmd: List[str], cwd: Path) -> Optional[Dict[str, str]]:
    if _bin_name(cmd[0]) != "rm":
        return None
    has_rec = any(t.startswith("-") and t != "--" and ("r" in t or "R" in t or t == "--recursive") for t in cmd[1:])
    if not has_rec:
        return None
    repo_root = resolve_repo_root(str(cwd))
    for target in cmd[1:]:
        if target.startswith("-"):
            continue
        hit = _is_protected_rm_target(target, cwd, repo_root)
        if hit:
            return {"decision": "deny", "reason": f"Blocked recursive rm targeting {hit}."}
    return None


def _check_redir_mutation(cmd: List[str]) -> Optional[Dict[str, str]]:
    for i, tok in enumerate(cmd):
        if tok not in (">", ">>", ">|") or i + 1 >= len(cmd):
            continue
        dst = cmd[i + 1]
        if dst == "/dev/null" or dst.startswith("&"):
            continue
        norm_dst = os.path.expanduser(dst).replace("\\", "/")
        if any(m in norm_dst for m in SENSITIVE_PATH_MARKERS):
            return {"decision": "deny", "reason": f"Blocked shell redirection modifying protected file `{dst}`."}
    return None


def _has_sensitive_marker(text: str) -> bool:
    norm = text.replace("\\", "/")
    return any(m in norm for m in SENSITIVE_PATH_MARKERS)


def _check_protected_file_mutation(cmd: List[str], raw_cmd: str) -> Optional[Dict[str, str]]:
    """Block actual shell/inline mutations of protected plugin/hook/config files without false-positiving `2>&1`."""
    redir = _check_redir_mutation(cmd)
    if redir:
        return redir
    head = _bin_name(cmd[0])
    is_sed_i = head == "sed" and any(a.startswith("-i") for a in cmd[1:])
    if (head in WRITE_BINS or is_sed_i) and _has_sensitive_marker(" ".join(os.path.expanduser(t) for t in cmd[1:])):
        return {"decision": "deny", "reason": f"Blocked `{head}` modification of protected plugin/hook/config files."}
    if head in ("python", "python3", "node", "ruby", "perl") and INLINE_WRITE_RE.search(raw_cmd) and _has_sensitive_marker(raw_cmd):
        return {"decision": "deny", "reason": f"Blocked inline `{head}` write targeting protected plugin/hook/config files."}
    return None


def _unwrap_runner_bin(cmd: List[str]) -> List[str]:
    head = _bin_name(cmd[0])
    if head in ("npx", "bunx") and len(cmd) > 1:
        return [t for t in cmd[1:] if not t.startswith("-")]
    if head == "pnpm" and len(cmd) > 2 and cmd[1] == "dlx":
        return [t for t in cmd[2:] if not t.startswith("-")]
    return list(cmd)


def _is_mainnet_broadcast(raw_cmd: str) -> bool:
    low = raw_cmd.lower()
    is_local = any(k in low for k in ("localhost", "127.0.0.1", "anvil", "sepolia", "holesky", "testnet", "devnet"))
    return (not is_local) and any(k in low for k in ("cast send", "--broadcast", "deploy"))


def _check_one_way_doors(effective: List[str], raw_cmd: str) -> Optional[Dict[str, str]]:
    if not effective:
        return None
    eff_head, rest = _bin_name(effective[0]), set(effective[1:])
    if eff_head in ONE_WAY_DEPLOY_BINS and (rest & {"deploy", "--prod", "up", "publish"}):
        return {"decision": "force_ask", "reason": f"Production deploy via `{eff_head}` is a one-way door."}
    if eff_head in PKG_PUBLISH_BINS and (rest & {"publish", "pub", "upload"}):
        return {"decision": "force_ask", "reason": f"Package publish via `{eff_head}` is a public one-way door."}
    if eff_head == "docker" and len(effective) > 1 and effective[1] == "push":
        return {"decision": "force_ask", "reason": "`docker push` publishes an image externally."}
    if eff_head in ("cast", "forge", "hardhat") and _is_mainnet_broadcast(raw_cmd):
        return {"decision": "force_ask", "reason": "Non-local on-chain broadcast is an irreversible one-way door."}
    return None


def _check_stakes_and_secrets(cmd: List[str], raw_cmd: str) -> Optional[Dict[str, str]]:
    head = _bin_name(cmd[0])
    if head == "aws" and any(s in cmd for s in ("get-secret-value", "get-parameter", "get-parameters")):
        return {"decision": "deny", "reason": "Blocked raw AWS secret retrieval command."}
    for hit in (_check_one_way_doors(_unwrap_runner_bin(cmd), raw_cmd), _check_protected_file_mutation(cmd, raw_cmd)):
        if hit:
            return hit
    if head not in ("grep", "rg", "git", "echo") and detect_secrets(raw_cmd):
        return {"decision": "deny", "reason": "Blocked command containing a high-confidence secret/credential literal."}
    return None


def _unwrap_subshell_c(cmd: List[str]) -> Optional[str]:
    if _bin_name(cmd[0]) not in SHELL_INTERPRETERS:
        return None
    for i, tok in enumerate(cmd[1:], start=1):
        if tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:] and i + 1 < len(cmd):
            return cmd[i + 1]
    return None


def _eval_segment(cmd: List[str], raw_cmd: str, work_dir: Path, config: Dict[str, Any], depth: int) -> Dict[str, str]:
    inner = _unwrap_subshell_c(cmd) if depth < 2 else None
    checks = (
        evaluate_shell_command(inner, cwd=str(work_dir), cfg=config, _depth=depth + 1) if inner else None,
        _check_rm_danger(cmd, work_dir),
        check_git_rules(cmd, config, work_dir),
        check_gh_rules(cmd, config, work_dir),
        _check_stakes_and_secrets(cmd, raw_cmd),
    )
    rank = {"allow": 0, "ask": 1, "force_ask": 2, "deny": 3}
    worst: Dict[str, str] = {"decision": "allow", "reason": ""}
    for chk in checks:
        if chk and rank.get(chk["decision"], 0) > rank.get(worst["decision"], 0):
            worst = chk
    return worst


def _next_work_dir(cmd: List[str], work_dir: Path) -> Optional[Path]:
    if _bin_name(cmd[0]) != "cd" or len(cmd) < 2 or cmd[1].startswith("-"):
        return None
    cand = Path(os.path.expanduser(cmd[1]))
    cand = cand if cand.is_absolute() else (work_dir / cand)
    try:
        return cand.resolve() if cand.is_dir() else work_dir
    except OSError:
        return work_dir


def evaluate_shell_command(
    command: str,
    cwd: Optional[str] = None,
    cfg: Optional[Dict[str, Any]] = None,
    _depth: int = 0,
) -> Dict[str, str]:
    """Evaluate a shell command and return {decision: allow|deny|force_ask, reason}."""
    if not command or not command.strip():
        return {"decision": "allow", "reason": ""}
    work_dir = Path(cwd or os.getcwd()).expanduser().resolve()
    config = cfg if cfg is not None else load_config(resolve_repo_root(str(work_dir)))
    segments, operators, parse_error = split_shell_segments(command)
    if parse_error:
        return {"decision": "force_ask", "reason": "Shell command has unbalanced quotes or syntax that could not be safely tokenized."}
    pipe_res = _check_pipe_and_exfil(segments, operators, command)
    if pipe_res:
        return pipe_res

    rank = {"allow": 0, "ask": 1, "force_ask": 2, "deny": 3}
    worst: Dict[str, str] = {"decision": "allow", "reason": ""}
    for seg in segments:
        cmd = _strip_env_wrappers(seg)
        if not cmd:
            continue
        moved = _next_work_dir(cmd, work_dir)
        if moved is not None:
            work_dir = moved
            continue
        res = _eval_segment(cmd, command, work_dir, config, _depth)
        if rank.get(res["decision"], 0) > rank.get(worst["decision"], 0):
            worst = res
            if worst["decision"] == "deny":
                return worst
    return worst
