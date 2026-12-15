"""Check the active host's installed declarations without running manifest text."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, NamedTuple

from .. import VERSION
from ..common import HOST_PATHS, installed_host
from .doctor_layout import CLAUDE_AGENTS, HOOKS, _obj, _read


class _Layout(NamedTuple):
    mcp: str
    hooks: str


_LAYOUTS = {
    "antigravity": _Layout("mcp_config.json", "hooks.json"),
    "claude": _Layout(".mcp.json", "hooks/hooks.json"),
    "cursor": _Layout("mcp.json", "platform/cursor/hooks.json"),
}
_EVENTS = {
    "antigravity": HOOKS,
    "claude": {name: step for name, step in HOOKS.items() if name != "PreInvocation"},
    "cursor": {"beforeShellExecution": "pre-tool-use", "afterFileEdit": "post-tool-use"},
}
_MATCHERS = {
    "antigravity": {"PreToolUse": "run_command|edit_file|write_file|call_mcp_tool|mcp_.*",
                    "PostToolUse": "run_command|edit_file|write_file"},
    "claude": {"PreToolUse": "Bash|Write|Edit|MultiEdit|mcp__.*", "PostToolUse": "Bash|Write|Edit|MultiEdit"},
}
# Compare the complete fixed Python bootstrap written by scripts/install.ps1.
_RUNNER = (
    "import os, runpy, sys; root = sys.argv.pop(1); os.environ['PLUGIN_ROOT'] = root; "
    "sys.path.insert(0, root); runpy.run_module(sys.argv.pop(1), run_name='__main__')"
)


def _selected_host(root: Path, home: Path, windows: bool) -> str:
    # A staged copy is probed in place but already points at its final installation.
    candidate = root
    stage = r"\.anvil-install-[0-9a-fA-F]{32}" if windows else r"\.anvil\.install\.[a-zA-Z0-9]{8}"
    if root.name == "anvil" and re.fullmatch(stage, root.parent.name):
        candidate = root.parent.parent / "anvil"
    return installed_host(candidate, home)


def _valid_manifest(host: str, manifest: dict[str, Any]) -> bool:
    if manifest.get("name") != "anvil" or manifest.get("version") != VERSION:
        return False
    if host == "antigravity":
        return True
    if manifest.get("hooks") != "./" + _LAYOUTS[host].hooks:
        return False
    if host == "claude":
        return manifest.get("agents") == CLAUDE_AGENTS and "mcpServers" not in manifest
    return (
        manifest.get("mcpServers") == "./mcp.json" and manifest.get("agents") == "./platform/cursor/agents"
        and manifest.get("rules") == "./platform/cursor/rules"
    )


def _inspect_adapters(root: Path, host: str, issues: list[str]) -> None:
    directory = Path("agents") if host == "antigravity" else Path("platform") / host / "agents"
    files = [directory / Path(name).name for name in CLAUDE_AGENTS]
    if host == "cursor":
        files.append(Path("platform/cursor/rules/anvil-core.mdc"))
    for relative in files:
        path = root / relative
        try:
            if path.is_file() and path.stat().st_size:
                continue
        except OSError as exc:
            issues.append(f"{relative.as_posix()}: {exc}")
            continue
        issues.append(f"{relative.as_posix()}: missing or empty {host} adapter")


def _valid_server(server: dict[str, Any], home: Path, host: str, windows: bool) -> bool:
    if windows:
        dest, data = (home / path for path in HOST_PATHS[host])
        command = sys.executable
        args = ["-I", "-B", "-X", "utf8", "-u", "-c", _RUNNER, str(dest), "server.mcp_server", "--data-dir", str(data)]
    else:
        command = "/bin/sh"
        prefix = "CLAUDE_PLUGIN" if host == "claude" else "PLUGIN"
        args = [f"${{{prefix}_ROOT}}/scripts/run-mcp.sh", "--data-dir", f"${{{prefix}_DATA}}"]
    return (
        server.get("command") == command and server.get("args") == args
        and server.get("type", "stdio") == "stdio" and server.get("env", {}) == {}
        and server.get("disabled", False) is False and "url" not in server
    )


def _hook_command(host: str, step: str, home: Path, windows: bool) -> str:
    if not windows:
        if host == "claude":
            return f'"${{CLAUDE_PLUGIN_ROOT}}/scripts/run-hook.sh" {step} --platform claude'
        suffix = " --platform cursor" if host == "cursor" else ""
        return f"./scripts/run-hook.sh {step}{suffix}"
    dest, data = (home / path for path in HOST_PATHS[host])
    launcher = str(dest / "scripts" / "run-hook.cmd")
    if host == "antigravity":
        return f'call "{launcher}" --installed-runtime "{sys.executable}" "{data}" {step} --platform antigravity'
    script, python, state = (part.replace("'", "''") for part in (launcher, sys.executable, str(data)))
    prefix = f"& '{script}' --installed-runtime '{python}' '{state}'"
    return f"{prefix} {step} --platform {host}; exit $LASTEXITCODE"


def _single(items: Any) -> dict[str, Any]:
    return _obj(items[0]) if isinstance(items, list) and len(items) == 1 else {}


def _handler(host: str, name: str, items: Any) -> dict[str, Any]:
    group = _single(items)
    matcher = _MATCHERS.get(host, {}).get(name)
    if group.get("matcher") != matcher:
        return {}
    if host == "claude" or matcher:
        if "command" in group:
            return {}
        return _single(group.get("hooks"))
    return group


def _valid_handler(host: str, handler: dict[str, Any], command: str, windows: bool) -> bool:
    if handler.get("command") != command:
        return False
    if host != "cursor" and handler.get("type") != "command":
        return False
    if host == "claude" and windows:
        return handler.get("shell") == "powershell"
    return True


def _inspect_hooks(root: Path, home: Path, host: str, issues: list[str], windows: bool) -> None:
    layout = _LAYOUTS[host]
    document = _read(root, layout.hooks, issues)
    events = _obj(document.get("anvil-hooks" if host == "antigravity" else "hooks"))
    if host == "antigravity" and events.get("enabled") is not True:
        issues.append(f"{layout.hooks}: anvil-hooks must be enabled")
    if host == "cursor" and document.get("version") != 1:
        issues.append(f"{layout.hooks}: expected Cursor hook version 1")
    for name, step in _EVENTS[host].items():
        handler = _handler(host, name, events.get(name))
        expected = _hook_command(host, step, home, windows)
        if not _valid_handler(host, handler, expected, windows):
            issues.append(f"{layout.hooks}: missing or invalid {host} {name} handler")


def inspect_host(root: Path, home: Path, issues: list[str], *, windows: bool = os.name == "nt") -> str:
    """Check declarations for the installed or staged host. A checkout has no host."""
    host = _selected_host(root, home, windows)
    if not host:
        return ""
    layout = _LAYOUTS[host]
    manifest = f".{host}-plugin/plugin.json"
    if not _valid_manifest(host, _read(root, manifest, issues)):
        issues.append(f"{manifest}: invalid Anvil identity or host adapter references")
    _inspect_adapters(root, host, issues)
    servers = _obj(_read(root, layout.mcp, issues).get("mcpServers"))
    name = "core" if host == "antigravity" else "anvil"
    if not _valid_server(_obj(servers.get(name)), home, host, windows):
        issues.append(f"{layout.mcp}: invalid {host} {name} launcher, interpreter or data path")
    _inspect_hooks(root, home, host, issues, windows)
    return host
