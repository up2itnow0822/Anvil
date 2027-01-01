"""Git helpers, bounded subprocesses, config, secret scrubbing and JSON previews."""
from __future__ import annotations

import hashlib
import json
import locale
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .result_pages import MAX_RESPONSE_CHARS as MAX_RESPONSE_CHARS
from .result_pages import compact_result

DEFAULT_TIMEOUT_SEC = 20

DEFAULT_CONFIG: Dict[str, Any] = {
    "protectedBranches": ["main", "master"],
    "allowMainPush": False,
    "allowMocks": False,
    "allowSecuritySinksOnEdit": False,
    "allowNoChecks": False,
    "hostContext": True,
    "verify": {"command": "", "timeoutSec": 180},
    "quality": {
        "maxNewFileLoc": 450,
        "maxFunctionLoc": 75,
        "maxComplexity": 12,
        "maxNesting": 4,
        "maxParams": 6,
        "minCloneLines": 8,
        "pathOverrides": {},
    },
    "contextRelay": {
        "warnTokens": 80000,
        "handoffTokens": 100000,
        "maxWindowTokens": 200000,
    },
}

# High-confidence secret patterns (ordered specifically to minimize false positives)
SECRET_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{30,}\b")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{24,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-api[0-9]{2}-[A-Za-z0-9_-]{24,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("slack_token", re.compile(r"\bxox[baprs]-[0-9]{10,}-[A-Za-z0-9-]{10,}\b")),
    ("stripe_live_key", re.compile(r"\b(?:sk|rk)_live_[0-9A-Za-z]{20,}\b")),
    ("jwt_token", re.compile(r"\beyJ[A-Za-z0-9_-]{12,}\.eyJ[A-Za-z0-9_-]{12,}\.[A-Za-z0-9_-]{16,}\b")),
    ("url_credentials", re.compile(r"\b(?:https?|postgres(?:ql)?|mysql|redis|mongodb(?:\+srv)?)://[^/\s:@]+:[^/\s@]{6,}@[^\s]+")),
    (
        "assigned_secret",
        re.compile(
            r"(?i)(?:api[_-]?key|secret[_-]?key|access[_-]?token|private[_-]?key|client[_-]?secret|auth[_-]?token|wallet[_-]?key|mnemonic)\s*[:=]\s*['\"]([A-Za-z0-9+/_=-]{20,})['\"]"
        ),
    ),
)

IGNORE_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
    ".turbo",
    ".cache",
    "coverage",
    ".anvil-tmp",
})


def plugin_root() -> Path:
    env_root = os.environ.get("PLUGIN_ROOT") or os.environ.get("CLAUDE_PLUGIN_ROOT")
    if env_root:
        return Path(env_root).resolve()
    return Path(__file__).resolve().parent.parent


HOST_PATHS = {
    "antigravity": (".gemini/config/plugins/anvil", ".gemini/antigravity/plugin_data/anvil"),
    "claude": (".claude/plugins/local/anvil", ".claude/plugin_data/anvil"),
    "cursor": (".cursor/plugins/anvil", ".cursor/plugin_data/anvil"),
}


def installed_host(root: Path, home: Path) -> str:
    for host, (plugin, _) in HOST_PATHS.items():
        if root == (home / plugin).resolve():
            return host
    return ""


def _default_data_dir() -> Path:
    home = Path.home()
    host = installed_host(Path(__file__).resolve().parents[1], home)
    if host:
        return home / HOST_PATHS[host][1]
    plugin, data = HOST_PATHS["antigravity"]
    if (home / data).is_dir() or (home / plugin).is_dir():
        return home / data
    return home / ".local/share/anvil"


def resolve_data_dir(explicit: Optional[str] = None) -> Path:
    raw = (
        explicit
        or os.environ.get("ANVIL_DATA_DIR")
        or os.environ.get("PLUGIN_DATA")
        or os.environ.get("CLAUDE_PLUGIN_DATA")
    )
    path = (Path(raw).expanduser() if raw else _default_data_dir()).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return path


def resolve_repo_root(cwd: Optional[str] = None) -> Path:
    start = Path(cwd or os.getcwd()).expanduser().resolve()
    if start.is_file():
        start = start.parent
    code, out, _ = run_proc(["git", "rev-parse", "--show-toplevel"], cwd=start, timeout=5)
    if code == 0 and out.strip():
        return Path(out.strip()).resolve()
    return start


def git_head_sha(repo_root: Path) -> str:
    code, out, _ = run_proc(["git", "rev-parse", "HEAD"], cwd=repo_root, timeout=5)
    return out.strip() if code == 0 and out.strip() else "NO_GIT_HEAD"


def git_branch(repo_root: Path) -> str:
    code, out, _ = run_proc(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root, timeout=5)
    return out.strip() if code == 0 and out.strip() else "unknown"


def git_dirty_files(repo_root: Path) -> List[str]:
    code, out, _ = run_proc(["git", "status", "--porcelain"], cwd=repo_root, timeout=5)
    if code != 0:
        return []
    files: List[str] = []
    for line in out.splitlines():
        if len(line) >= 4:
            path_part = line[3:].strip()
            if " -> " in path_part:
                path_part = path_part.split(" -> ", 1)[1].strip()
            if path_part:
                files.append(path_part)
    return files


def _timeout_text(part: Any) -> str:
    # TimeoutExpired can expose raw bytes even when text mode was requested.
    if isinstance(part, bytes):
        text = part.decode(locale.getpreferredencoding(False), errors="replace")
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return part or ""


def timeout_result(exc: subprocess.TimeoutExpired, timeout: float) -> Tuple[int, str, str]:
    err = _timeout_text(exc.stderr)
    separator = "\n" if err and not err.endswith("\n") else ""
    return 124, _timeout_text(exc.stdout), f"{err}{separator}Timed out after {timeout}s"


def run_proc(
    cmd: Sequence[str],
    cwd: Optional[Path] = None,
    timeout: float = DEFAULT_TIMEOUT_SEC,
    env: Optional[Dict[str, str]] = None,
    stdin_text: Optional[str] = None,
) -> Tuple[int, str, str]:
    try:
        proc = subprocess.run(
            list(cmd),
            cwd=str(cwd) if cwd else None,
            env=env,
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired as exc:
        return timeout_result(exc, timeout)
    except OSError as exc:
        return 127, "", str(exc)


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = dict(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], val)
        else:
            merged[key] = val
    return merged


def _load_json_safe(path: Path) -> Dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def load_config(repo_root: Optional[Path] = None) -> Dict[str, Any]:
    cfg = deep_merge(DEFAULT_CONFIG, {})
    global_candidates = [
        Path.home() / ".gemini" / "config" / "anvil.json",
        Path.home() / ".claude" / "guardrails.json",
    ]
    for path in global_candidates:
        cfg = deep_merge(cfg, _load_json_safe(path))
    if repo_root:
        for rel in (".anvil.json", ".claude/guardrails.json"):
            cfg = deep_merge(cfg, _load_json_safe(repo_root / rel))
    return cfg


def shannon_entropy(text: str) -> float:
    if not text:
        return 0.0
    counts: Dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    length = float(len(text))
    return -sum((c / length) * math.log2(c / length) for c in counts.values())


def is_placeholder_value(val: str) -> bool:
    low = val.strip().lower()
    markers = (
        "example",
        "placeholder",
        "changeme",
        "your_",
        "your-",
        "replace_me",
        "dummy",
        "test_",
        "fake_",
        "redacted",
        "xxxx",
        "000000",
        "123456",
        "sample",
    )
    return any(m in low for m in markers) or len(set(low)) <= 4


def detect_secrets(text: str) -> List[Dict[str, Any]]:
    findings: List[Dict[str, Any]] = []
    if not text:
        return findings
    for kind, pattern in SECRET_PATTERNS:
        for match in pattern.finditer(text):
            raw_val = match.group(1) if match.lastindex else match.group(0)
            if is_placeholder_value(raw_val):
                continue
            if kind == "assigned_secret" and shannon_entropy(raw_val) < 3.4:
                continue
            line_no = text.count("\n", 0, match.start()) + 1
            preview = raw_val[:6] + "..." + raw_val[-4:] if len(raw_val) > 14 else "***"
            findings.append({"kind": kind, "line": line_no, "preview": preview})
    return findings


def scrub_secrets(text: str) -> str:
    if not text:
        return text
    cleaned = text
    for kind, pattern in SECRET_PATTERNS:
        def _repl(m: re.Match[str], _kind: str = kind) -> str:
            raw = m.group(1) if m.lastindex else m.group(0)
            if is_placeholder_value(raw):
                return m.group(0)
            if _kind == "assigned_secret" and shannon_entropy(raw) < 3.4:
                return m.group(0)
            return m.group(0).replace(raw, f"[REDACTED:{_kind}]")
        cleaned = pattern.sub(_repl, cleaned)
    return cleaned


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def iter_source_files(
    root: Path, extensions: Optional[Sequence[str]] = None, *, extra_ignored_dirs: Sequence[str] = (),
) -> List[Path]:
    ext_set = {e.lower() for e in extensions} if extensions else None
    ignored = IGNORE_DIRS.union(extra_ignored_dirs)
    found: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in ignored and not d.startswith(".anvil-"))
        for fname in sorted(filenames):
            fpath = Path(dirpath) / fname
            if fpath.is_symlink():
                continue
            if ext_set is not None and fpath.suffix.lower() not in ext_set:
                continue
            found.append(fpath)
    return found


def find_cli(name: str, repo_root: Optional[Path] = None) -> Optional[str]:
    if repo_root:
        local_candidates = [
            repo_root / "node_modules" / ".bin" / name,
            repo_root / ".venv" / "bin" / name,
            repo_root / "venv" / "bin" / name,
        ]
        for cand in local_candidates:
            if cand.is_file() and os.access(cand, os.X_OK):
                return str(cand)
    return shutil.which(name)


def cap_payload(
    payload: Dict[str, Any],
    data_dir: Optional[Path] = None,
    label: str = "anvil",
    max_chars: int = MAX_RESPONSE_CHARS,
) -> Dict[str, Any]:
    """Keep a compact preview and save the complete JSON when it exceeds the budget."""
    serialized = json.dumps(payload, ensure_ascii=True, indent=2, sort_keys=True, default=str)
    if len(serialized) <= max_chars:
        return payload
    return compact_result(payload, serialized, data_dir or resolve_data_dir(), max_chars)


def atomic_write_text(
    path: Path, content: str, mode: Optional[int] = None, *, temp_dir: Optional[Path] = None,
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(temp_dir or path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content)
        if mode is not None:
            os.chmod(tmp_name, mode)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
