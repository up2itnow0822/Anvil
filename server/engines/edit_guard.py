"""Deterministic edit/write/MCP guard: net-new security sinks, mocks, secrets, self-protection, path containment."""
from __future__ import annotations

import ast
import fnmatch
import json
import os
import re
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..common import detect_secrets, load_config, plugin_root, resolve_repo_root
from .security_ast import TEXT_SINK_EXTS, scan_agentic_surface, scan_python_ast, scan_text_sinks

CODE_EXTENSIONS = frozenset({
    ".py", ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs",
    ".go", ".rs", ".java", ".kt", ".rb", ".php", ".cs", ".swift",
})

SECURITY_DETECTOR_FILES: Tuple[str, ...] = (
    "security.py", "security_ast.py", "shell_guard.py", "edit_guard.py", "test_guards_security.py",
)
TEST_FILENAME_GLOBS: Tuple[str, ...] = ("test_*.py", "*_test.*", "*.test.*", "*.spec.*")
BLOCKING_SINK_SEVERITIES = frozenset({"critical", "high"})

MOCK_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("python_unittest_mock", re.compile(r"\b(?:from\s+unittest(?:\.mock)?\s+import\s+.*\b(?:mock|MagicMock|AsyncMock|patch)\b|import\s+unittest\.mock|\bMagicMock\s*\(|\bAsyncMock\s*\(|@patch\s*\(|mock\.patch\s*\()")),
    ("pytest_mock_monkeypatch", re.compile(r"\b(?:mocker\.patch|monkeypatch\.setattr|monkeypatch\.setitem)\b")),
    ("js_jest_vitest_mock", re.compile(r"\b(?:jest|vi)\.(?:mock|fn|spyOn|doMock)\s*\(")),
    ("js_sinon_nock_msw", re.compile(r"\b(?:sinon\.(?:stub|mock|spy|fake)|nock\s*\(|setupServer\s*\(|http\.(?:get|post)\([^)]*HttpResponse)\b")),
    ("go_rust_java_ruby_mock", re.compile(r"\b(?:gomock\.NewController|Mockito\.mock|mockk<|#\[automock\]|allow_any_instance_of|instance_double\s*\()")),
    ("fake_stub_class", re.compile(r"\bclass\s+(?:Mock|Fake|Stub)[A-Z][A-Za-z0-9_]*\b")),
)

PROTECTED_CONFIG_SUBSTRINGS = (
    "/.gemini/config/config.json",
    "/.claude/settings.json",
)

MEMORY_MCP_HINT = re.compile(r"(?i)(mapme|memory|mem0|mempalace|memsearch|palace|adapter|remember|propose_link)")
AWS_SECRET_MCP_HINT = re.compile(r"(?i)(secretsmanager|get_secret|get-secret-value|ssm.*get_parameter)")


def _is_anvil_detector_file(file_path: str, names: Tuple[str, ...]) -> bool:
    """Only exempt detector source files inside Anvil's installed or source `server/` tree, never user repos."""
    try:
        resolved = Path(file_path).expanduser().resolve()
    except OSError:
        return False
    if resolved.name not in names:
        return False
    own_root = plugin_root().resolve()
    if str(resolved).startswith(str(own_root) + os.sep):
        return True
    for parent in resolved.parents:
        manifest = parent / ".antigravity-plugin" / "plugin.json"
        if manifest.is_file() and '"name": "anvil"' in manifest.read_text(encoding="utf-8", errors="ignore"):
            rel = str(resolved.relative_to(parent)).replace("\\", "/")
            return rel.startswith(("server/", "tests/"))
    return False


def count_mock_hits(text: str) -> Dict[str, int]:
    hits: Dict[str, int] = {}
    if not text:
        return hits
    for name, pat in MOCK_PATTERNS:
        matches = pat.findall(text)
        if matches:
            hits[name] = len(matches)
    return hits


def check_net_new_mocks(
    file_path: str,
    new_text: str,
    old_text: str = "",
    cfg: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, str]]:
    """Block net-new mocks/stubs/fakes unless allowMocks=true; touching legacy mocked files is allowed."""
    if (cfg or {}).get("allowMocks", False):
        return None
    if Path(file_path).suffix.lower() not in CODE_EXTENSIONS:
        return None
    if _is_anvil_detector_file(file_path, ("edit_guard.py", "quality.py", "quality_ast.py")):
        return None

    new_hits = count_mock_hits(new_text)
    if not new_hits:
        return None
    old_hits = count_mock_hits(old_text)
    net_new = [f"{k} (+{v - old_hits.get(k, 0)})" for k, v in new_hits.items() if v > old_hits.get(k, 0)]
    if not net_new:
        return None
    return {
        "decision": "deny",
        "reason": (
            f"Blocked net-new mock/stub introduction ({', '.join(net_new)}) in `{Path(file_path).name}`. "
            "Test against real local implementations or opt in via `.anvil.json` `\"allowMocks\": true`."
        ),
    }


def check_self_protection(file_path: str, installed_dir: Optional[Path] = None) -> Optional[Dict[str, str]]:
    """Protect Antigravity/Claude config.json and the ENTIRE live installed plugin directory."""
    try:
        resolved = Path(file_path).expanduser().resolve()
    except OSError:
        return None
    norm = str(resolved).replace("\\", "/")
    for sub in PROTECTED_CONFIG_SUBSTRINGS:
        if norm.endswith(sub):
            return {
                "decision": "deny",
                "reason": f"Blocked direct edit of `{resolved.name}`. Manage settings through the official UI/CLI.",
            }
    live_dir = (installed_dir or (Path.home() / ".gemini" / "config" / "plugins" / "anvil")).resolve()
    if resolved == live_dir or str(resolved).startswith(str(live_dir) + os.sep):
        rel = str(resolved.relative_to(live_dir)).replace("\\", "/") if resolved != live_dir else ""
        if rel in ("hooks.json", "mcp_config.json", "scripts/run-hook.sh", "scripts/_find_python.sh", "scripts/run-mcp.sh"):
            return {
                "decision": "deny",
                "reason": f"Blocked direct edit of live security hook/shim `{rel}`. Edit source repo and run `scripts/install.sh --upgrade`.",
            }
        return {
            "decision": "force_ask",
            "reason": f"Modifying live installed plugin path `{rel or live_dir.name}` requires explicit approval.",
        }
    return None


def check_symlink_escape(file_path: str, workspace_root: Optional[Path]) -> Optional[Dict[str, str]]:
    if not workspace_root:
        return None
    raw = Path(file_path).expanduser()
    if not raw.is_symlink():
        return None
    target = raw.resolve()
    for sens in (Path.home() / ".ssh", Path.home() / ".aws", Path.home() / ".gnupg", Path.home() / ".gemini" / "config"):
        sens_r = sens.resolve()
        if target == sens_r or str(target).startswith(str(sens_r) + os.sep):
            return {"decision": "deny", "reason": f"Blocked symlink write escaping into sensitive directory `{sens_r}`."}
    return None


def _read_existing_text(file_path: str) -> str:
    existing = Path(file_path).expanduser()
    if not existing.is_file():
        return ""
    try:
        return existing.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def _join_edit_list(edits: list) -> Tuple[str, str]:
    valid = [ed for ed in edits if isinstance(ed, dict)]
    new_txt = "\n".join(str(ed.get("Replacement", "")) for ed in valid)
    old_txt = "\n".join(str(ed.get("Target", "")) for ed in valid)
    return new_txt, old_txt


def _extract_edit_texts(tool_name: str, file_path: str, args: Dict[str, Any]) -> Tuple[str, str]:
    if tool_name.lower() in ("write_file", "write"):
        return str(args.get("Content") or args.get("content") or ""), _read_existing_text(file_path)
    edits = args.get("Edits")
    if isinstance(edits, list):
        return _join_edit_list(edits)
    return str(args.get("Replacement") or args.get("new_string") or ""), str(args.get("Target") or args.get("old_string") or "")


def _check_net_new_secrets(file_path: str, new_text: str, old_text: str) -> Optional[Dict[str, str]]:
    if _is_anvil_detector_file(file_path, ("common.py", "security.py", "security_ast.py")):
        return None
    new_sec = detect_secrets(new_text)
    if not new_sec:
        return None
    old_kinds = {s["kind"] for s in detect_secrets(old_text)}
    fresh = [s for s in new_sec if s["kind"] not in old_kinds or not old_text]
    if not fresh:
        return None
    kinds = ", ".join(sorted({s["kind"] for s in fresh}))
    return {
        "decision": "deny",
        "reason": f"Blocked writing high-confidence secret literal ({kinds}) into `{Path(file_path).name}`.",
    }


def _relative_posix(file_path: str, repo_root: Optional[Path]) -> str:
    raw = Path(file_path).expanduser()
    if not raw.is_absolute():
        return raw.as_posix().lstrip("./")
    try:
        resolved = raw.resolve()
    except OSError:
        return raw.name
    if repo_root is not None:
        try:
            return resolved.relative_to(repo_root.resolve()).as_posix()
        except ValueError:
            pass
    for marker in ("skills", "agents", "rules", ".agents", "tests"):
        if marker in resolved.parts:
            idx = len(resolved.parts) - 1 - resolved.parts[::-1].index(marker)
            return "/".join(resolved.parts[idx:])
    return resolved.name


def _is_test_path(rel: str, name: str) -> bool:
    if "tests" in rel.split("/")[:-1]:
        return True
    low = name.lower()
    return any(fnmatch.fnmatch(low, pat) for pat in TEST_FILENAME_GLOBS)


def _scan_python_sinks(text: str, rel: str) -> List[Dict[str, Any]]:
    if not text:
        return []
    try:
        ast.parse(text)
    except SyntaxError:
        dedented = textwrap.dedent(text)
        if dedented == text:
            return []
        return scan_python_ast(dedented, rel)
    return scan_python_ast(text, rel)


def _count_blocking_security_sinks(fpath: Path, rel: str, text: str, is_test: bool) -> Dict[str, int]:
    if not text:
        return {}
    findings: List[Dict[str, Any]] = []
    suffix = fpath.suffix.lower()
    if not is_test:
        if suffix == ".py":
            findings.extend(_scan_python_sinks(text, rel))
        if suffix in TEXT_SINK_EXTS:
            findings.extend(scan_text_sinks(rel, text))
    findings.extend(scan_agentic_surface(fpath, rel, text))
    counts: Dict[str, int] = {}
    for item in findings:
        if item.get("severity") in BLOCKING_SINK_SEVERITIES:
            rule = str(item["rule"])
            counts[rule] = counts.get(rule, 0) + 1
    return counts


def check_net_new_security_sinks(
    file_path: str,
    new_text: str,
    old_text: str = "",
    cfg: Optional[Dict[str, Any]] = None,
    repo_root: Optional[Path] = None,
) -> Optional[Dict[str, str]]:
    """Block net-new critical/high Tier 0 OWASP sinks and agentic poisoning unless opted out."""
    if (cfg or {}).get("allowSecuritySinksOnEdit", False):
        return None
    if _is_anvil_detector_file(file_path, SECURITY_DETECTOR_FILES):
        return None

    fpath = Path(file_path).expanduser()
    rel = _relative_posix(file_path, repo_root)
    is_test = _is_test_path(rel, fpath.name)
    new_counts = _count_blocking_security_sinks(fpath, rel, new_text, is_test)
    if not new_counts:
        return None
    old_counts = _count_blocking_security_sinks(fpath, rel, old_text, is_test)
    net_new = [
        f"{rule} (+{cnt - old_counts.get(rule, 0)})"
        for rule, cnt in sorted(new_counts.items())
        if cnt > old_counts.get(rule, 0)
    ]
    if not net_new:
        return None
    return {
        "decision": "deny",
        "reason": (
            f"Blocked net-new Tier 0 security sink ({', '.join(net_new)}) in `{fpath.name}`. "
            "Use safe parameterized/sanitized APIs or opt out via `.anvil.json` `\"allowSecuritySinksOnEdit\": true`."
        ),
    }


def evaluate_file_mutation(
    tool_name: str,
    args: Dict[str, Any],
    cwd: Optional[str] = None,
    cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    """Evaluate write_file / edit_file / Write / Edit tool calls."""
    file_path = str(args.get("Path") or args.get("file_path") or args.get("TargetFile") or "")
    if not file_path:
        return {"decision": "allow", "reason": ""}

    repo_root = resolve_repo_root(str(Path(cwd or os.getcwd()).expanduser().resolve()))
    config = cfg if cfg is not None else load_config(repo_root)

    for pre_check in (check_self_protection(file_path), check_symlink_escape(file_path, repo_root)):
        if pre_check:
            return pre_check

    new_text, old_text = _extract_edit_texts(tool_name, file_path, args)
    for check in (
        _check_net_new_secrets(file_path, new_text, old_text),
        check_net_new_security_sinks(file_path, new_text, old_text, config, repo_root),
        check_net_new_mocks(file_path, new_text, old_text, config),
    ):
        if check:
            return check
    return {"decision": "allow", "reason": ""}


def evaluate_mcp_call(tool_name: str, args: Dict[str, Any]) -> Dict[str, str]:
    """Block secrets written to memory MCPs and raw AWS secret reads via MCP (PascalCase + snake_case)."""
    effective_name = tool_name
    if tool_name == "call_mcp_tool":
        srv = args.get("ServerName") or args.get("server_name") or ""
        tnm = args.get("ToolName") or args.get("tool_name") or ""
        effective_name = f"{srv}_{tnm}"

    serialized = json.dumps(args, default=str)
    if AWS_SECRET_MCP_HINT.search(effective_name):
        return {"decision": "deny", "reason": f"Blocked raw AWS secret retrieval through MCP tool `{effective_name}`."}
    if MEMORY_MCP_HINT.search(effective_name):
        secrets = detect_secrets(serialized)
        if secrets:
            kinds = ", ".join(sorted({s["kind"] for s in secrets}))
            return {"decision": "deny", "reason": f"Blocked writing credential/secret ({kinds}) into persistent memory MCP `{effective_name}`."}
    return {"decision": "allow", "reason": ""}
