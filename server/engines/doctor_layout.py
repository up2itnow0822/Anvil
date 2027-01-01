"""Recognize Anvil's shipped layouts and check their declarations without executing them."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .. import VERSION
from ..tool_inputs import TOOL_SPECS

FULL = "full"
CLAUDE = "claude-plugin"
DESKTOP = "claude-desktop"
CHATGPT = "chatgpt-plugin"
CODEX = "codex-mcp-plugin"
CODEX_CATALOG_FILE = ".agents/plugins/marketplace.json"
CODEX_MARKETPLACE = {"name": "anvil-local", "plugins": [{
    "name": "anvil", "source": {"source": "local", "path": "./"},
    "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
    "category": "Developer Tools",
}]}
TOOL_NAMES = {spec["name"] for spec in TOOL_SPECS}
DIRECT_COMMANDS = {"bin/anvil", "scripts/run-cli.sh", "scripts/run-hook.sh", "scripts/install.sh"}
SKILLS = ("build", "doctor", "maintain", "market", "plan", "relay", "research", "review", "ship", "uat", "ue")
CLAUDE_AGENTS = [f"./platform/claude/agents/anvil-{name}.md" for name in ("code-critic", "security-auditor", "scout")]
ANTIGRAVITY_AGENTS = [f"agents/anvil-{name}.md" for name in ("code-critic", "security-auditor", "scout")]
VALID_ANTIGRAVITY_AGENT_TOOLS = frozenset({
    "read_file", "view_file", "edit_file", "write_file", "run_command", "manage_task",
    "search_web", "send_message", "list_dir", "grep_search", "find_by_name",
    "replace_file_content", "multi_replace_file_content",
})
HOOKS = {
    "SessionStart": "session-start", "PreInvocation": "pre-invocation", "PreToolUse": "pre-tool-use",
    "PostToolUse": "post-tool-use", "Stop": "stop",
}


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _read(root: Path, path: str, issues: list[str]) -> dict[str, Any]:
    try:
        data = json.loads((root / path).read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("expected a JSON object")
        return data
    except FileNotFoundError:
        issues.append(f"Missing {path}")
    except (ValueError, OSError, RecursionError) as exc:
        issues.append(f"Invalid {path}: {str(exc)[:150]}")
    return {}


def distribution(root: Path) -> str:
    # The full installation also contains the Claude and Cursor adapters.
    # Use independent signals so losing a required file cannot disable its check.
    if any((root / p).exists() for p in (".antigravity-plugin", "mcp_config.json", "hooks.json", "scripts/install.sh")):
        return FULL
    if any((root / p).exists() for p in (".claude-plugin", ".mcp.json", "hooks/hooks.json")):
        return CLAUDE
    if (root / "manifest.json").exists() or (root / "icon.png").exists():
        return DESKTOP
    if any((root / p).exists() for p in ("plugin.json", ".codex-plugin", CODEX_CATALOG_FILE)):
        return _openai_distribution(root)
    return FULL


def _openai_distribution(root: Path) -> str:
    if any((root / p).exists() for p in (CODEX_CATALOG_FILE, "mcp.json", "scripts/run-mcp.sh", "scripts/run-mcp.cmd")):
        return CODEX
    for path in ("plugin.json", ".codex-plugin/plugin.json"):
        if {"mcp", "mcpServers"} & _read(root, path, []).keys():
            return CODEX
    return CHATGPT


def _manifest(root: Path, path: str, issues: list[str]) -> dict[str, Any]:
    data = _read(root, path, issues)
    if data.get("name") != "anvil" or data.get("version") != VERSION:
        issues.append(f"{path} must declare anvil version {VERSION}")
    return data


def _required(root: Path, files: list[str], issues: list[str]) -> None:
    for name in files:
        path = root / name
        if not path.is_file():
            issues.append(f"Missing {name}")
        elif not path.stat().st_size:
            issues.append(f"Empty {name}")
        elif os.name != "nt" and name in DIRECT_COMMANDS and not os.access(path, os.X_OK):
            issues.append(f"{name} is not executable (chmod 0755 required)")


def _launchers(edition: str, *, release: bool) -> list[str]:
    files = ["bin/anvil", "scripts/_find_python.sh", "scripts/run-cli.sh"]
    if edition != CHATGPT:
        files.extend(["scripts/run-mcp.sh", "scripts/run-mcp-http.sh"])
    if edition in (FULL, CLAUDE):
        files.append("scripts/run-hook.sh")
    if edition == FULL:
        files.extend(["scripts/install.sh", "scripts/verify_doctor.py"])
    if (release or os.name == "nt") and edition in (FULL, CLAUDE, CODEX):
        files.extend(["scripts/run-python.cmd", "scripts/run-cli.cmd", "scripts/run-mcp.cmd"])
        if edition != CODEX:
            files.append("scripts/run-hook.cmd")
        if edition == FULL:
            files.append("scripts/install.ps1")
    return files


def _rules_and_skills(root: Path, issues: list[str]) -> None:
    _required(root, ["rules/AGENTS.md"] + [f"skills/anvil-{name}/SKILL.md" for name in SKILLS], issues)
    rules = root / "rules/AGENTS.md"
    if rules.is_file():
        try:
            raw = rules.read_bytes()
        except OSError as exc:
            issues.append(f"Cannot read rules/AGENTS.md: {exc}")
            return
        if raw.startswith(b"\xef\xbb\xbf"):
            issues.append("rules/AGENTS.md has UTF-8 BOM")
        if len(raw) > 3500 or len(raw.decode("utf-8", errors="replace").splitlines()) > 80:
            issues.append("Invariant I-1 violated: rules/AGENTS.md exceeds 80 lines or 3500 bytes")


def _core_launcher(command: Any, args: Any) -> bool:
    if command == "/bin/sh":
        return args == ["${PLUGIN_ROOT}/scripts/run-mcp.sh", "--data-dir", "${PLUGIN_DATA}"]
    return os.name == "nt" and _windows_launcher(command, args)


def _windows_launcher(command: Any, args: Any) -> bool:
    if not isinstance(command, str) or not Path(command).is_absolute():
        return False
    # The Windows installer writes the final paths before probing the staged copy.
    if not isinstance(args, list) or len(args) != 11 or not all(isinstance(arg, str) for arg in args):
        return False
    return (
        args[:6] == ["-I", "-B", "-X", "utf8", "-u", "-c"] and "runpy.run_module" in args[6]
        and Path(args[7]).is_absolute() and args[8:10] == ["server.mcp_server", "--data-dir"]
        and Path(args[10]).is_absolute()
    )


def _extract_tool_items(frontmatter: list[str]) -> list[str]:
    tools: list[str] = []
    in_tools = False
    for raw in frontmatter:
        stripped = raw.strip()
        if stripped.startswith("tools:"):
            rest = stripped[6:].strip()
            if rest.startswith("[") and rest.endswith("]"):
                return [t.strip().strip("'\"") for t in rest[1:-1].split(",") if t.strip()]
            in_tools = not rest
        elif in_tools and stripped.startswith("- "):
            tools.append(stripped[2:].strip().strip("'\""))
        elif in_tools and stripped and not raw[0].isspace():
            break
    return tools


def _parse_agent_tools(text: str) -> list[str] | None:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    return _extract_tool_items(lines[1:end]) if end is not None else None


def _check_antigravity_agents(root: Path, issues: list[str]) -> None:
    _required(root, ANTIGRAVITY_AGENTS, issues)
    for rel in ANTIGRAVITY_AGENTS:
        path = root / rel
        if not path.is_file():
            continue
        tools = _parse_agent_tools(path.read_text(encoding="utf-8", errors="replace"))
        if tools is None:
            continue
        for tool in tools:
            if tool in VALID_ANTIGRAVITY_AGENT_TOOLS:
                continue
            hint = " (use inheritMcp: true instead of call_mcp_tool in tools)" if tool == "call_mcp_tool" else ""
            issues.append(f"{rel}: unknown Antigravity agent tool '{tool}'{hint}")


def _check_core(root: Path, issues: list[str]) -> None:
    _manifest(root, ".antigravity-plugin/plugin.json", issues)
    if os.name != "nt" and not os.access(root / "scripts/run-mcp.sh", os.X_OK):
        issues.append("Full installations require an executable scripts/run-mcp.sh")
    if (root / "plugin.json").exists():
        issues.append("Invariant I-9 violated: root plugin.json present (use .antigravity-plugin/plugin.json)")
    _check_antigravity_agents(root, issues)
    _check_core_mcp(root, issues)


def _check_core_mcp(root: Path, issues: list[str]) -> None:
    servers = _obj(_read(root, "mcp_config.json", issues).get("mcpServers"))
    core = _obj(servers.get("core"))
    if not _core_launcher(core.get("command"), core.get("args")):
        issues.append("mcp_config.json invalid core launch command or args")
    for name, server in servers.items():
        config = _obj(server)
        if config.get("variables") or {"PLUGIN_ROOT", "PLUGIN_DATA"} & _obj(config.get("env")).keys():
            issues.append(f"mcp_config.json: {name} declares variables or duplicates PLUGIN_ROOT/PLUGIN_DATA")
        eager = {n for n, t in _obj(config.get("tools")).items() if _obj(t).get("eager")}
        if len(eager) > 3 or (name == "core" and eager != {"anvil_map", "anvil_quality", "anvil_security"}):
            issues.append(f"mcp_config.json: invalid eager tools for {name}")


def _check_hooks(root: Path, claude: bool, issues: list[str]) -> None:
    path, key = ("hooks/hooks.json", "hooks") if claude else ("hooks.json", "anvil-hooks")
    events = _obj(_read(root, path, issues).get(key))
    if not claude and events.get("enabled") is not True:
        issues.append("hooks.json: anvil-hooks must be enabled")
    for name, step in HOOKS.items():
        if claude and name == "PreInvocation":
            continue
        groups = events.get(name)
        if not _valid_hook(groups, step, claude):
            issues.append(f"{path}: missing or invalid {name} command")


def _valid_hook(groups: Any, step: str, claude: bool) -> bool:
    if not isinstance(groups, list) or len(groups) != 1:
        return False
    group = _obj(groups[0])
    if step in ("pre-tool-use", "post-tool-use"):
        expected = "Bash" if claude else "run_command"
        matcher = group.get("matcher")
        if not isinstance(matcher, str) or expected not in matcher.split("|"):
            return False
    entries = group.get("hooks", [] if claude else groups)
    if not isinstance(entries, list) or len(entries) != 1:
        return False
    return _hook_command(_obj(entries[0]), step, claude)


def _hook_command(handler: dict[str, Any], step: str, claude: bool) -> bool:
    command = handler.get("command")
    if handler.get("type") != "command" or not isinstance(command, str):
        return False
    if claude:
        return command == f'"${{CLAUDE_PLUGIN_ROOT}}/scripts/run-hook.sh" {step} --platform claude'
    if os.name == "nt" and "run-hook.cmd" in command:
        return command.endswith(f" {step} --platform antigravity")
    return command == f"./scripts/run-hook.sh {step}"


def _check_claude(root: Path, issues: list[str]) -> None:
    manifest = _manifest(root, ".claude-plugin/plugin.json", issues)
    if manifest.get("hooks") != "./hooks/hooks.json" or manifest.get("agents") != CLAUDE_AGENTS:
        issues.append(".claude-plugin/plugin.json: invalid hooks or agents")
    _required(root, CLAUDE_AGENTS, issues)
    entries = _read(root, ".claude-plugin/marketplace.json", issues).get("plugins")
    plugins = [_obj(p) for p in entries] if isinstance(entries, list) else []
    local = [p for p in plugins if p.get("name") == "anvil" and p.get("source") in (".", "./")]
    if len(local) != 1 or local[0].get("version") != VERSION:
        issues.append(".claude-plugin/marketplace.json: missing matching local Anvil entry")
    servers = _obj(_read(root, ".mcp.json", issues).get("mcpServers"))
    expected = ["${CLAUDE_PLUGIN_ROOT}/scripts/run-mcp.sh", "--data-dir", "${CLAUDE_PLUGIN_DATA}"]
    if servers.get("anvil") != {"command": "/bin/sh", "args": expected}:
        issues.append(".mcp.json: invalid Anvil MCP launcher")


def _check_desktop(root: Path, issues: list[str]) -> None:
    manifest = _manifest(root, "manifest.json", issues)
    if manifest.get("manifest_version") != "0.3" or manifest.get("icon") != "icon.png":
        issues.append("manifest.json: invalid manifest_version or icon")
    _required(root, ["icon.png"], issues)
    server = _obj(manifest.get("server"))
    if server.get("type") != "python" or server.get("entry_point") != "server/mcp_server.py":
        issues.append("manifest.json: invalid server type or entry_point")
    if server.get("mcp_config") != {
        "command": "python3", "args": ["-u", "-m", "server.mcp_server"],
        "env": {"PYTHONPATH": "${__dirname}", "PLUGIN_ROOT": "${__dirname}"},
    }:
        issues.append("manifest.json: invalid server.mcp_config")
    compatibility = _obj(manifest.get("compatibility"))
    platforms = compatibility.get("platforms", ["darwin", "linux", "win32"])
    runtime = _obj(compatibility.get("runtimes")).get("python", ">=3.9.0")
    if not isinstance(platforms, list) or not all(p in platforms for p in ("darwin", "linux", "win32")) or runtime != ">=3.9.0":
        issues.append("manifest.json: invalid compatibility for Anvil's supported platforms or Python versions")
    if not valid_tools(manifest.get("tools")):
        issues.append("manifest.json: expected the eight Anvil tools")


def valid_tools(tools: Any) -> bool:
    if not isinstance(tools, list) or len(tools) != 8:
        return False
    names = [_obj(t).get("name") for t in tools]
    return all(isinstance(n, str) for n in names) and set(names) == TOOL_NAMES


def _is_codex_cache(root: Path) -> bool:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").resolve()
    return root.parent.name == "anvil" and root.parent.parent.parent == home / "plugins/cache"


def _check_codex_catalog(root: Path, issues: list[str]) -> None:
    # A host cache can contain the plugin without its registration catalog.
    if not (root / CODEX_CATALOG_FILE).exists() and _is_codex_cache(root):
        return
    before = len(issues)
    catalog = _read(root, CODEX_CATALOG_FILE, issues)
    if len(issues) == before and any(catalog.get(key) != value for key, value in CODEX_MARKETPLACE.items()):
        issues.append(f"Invalid {CODEX_CATALOG_FILE}: expected the local Anvil entry in anvil-local")


def _check_openai(root: Path, edition: str, issues: list[str]) -> None:
    _required(root, ["assets/icon.png"], issues)
    public = _manifest(root, "plugin.json", issues)
    compat = _manifest(root, ".codex-plugin/plugin.json", issues)
    extension = _obj(_obj(public.get("extensions")).get("com.openai"))
    icons = {"light": "./assets/icon.png", "dark": "./assets/icon.png"}
    if extension.get("icons") != icons or compat.get("icons") != icons:
        issues.append("plugin.json and .codex-plugin/plugin.json must declare the OpenAI icons")
    if public.get("$schema") != "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json":
        issues.append("plugin.json: invalid Agent Plugins schema")
    if public.get("skills") != "./skills/" or compat.get("skills") != "./skills/":
        issues.append("plugin.json and .codex-plugin/plugin.json must reference ./skills/")
    if edition == CODEX:
        _check_codex_catalog(root, issues)
        if public.get("mcpServers") != "./mcp.json":
            issues.append("plugin.json: expected mcpServers pointing to ./mcp.json")
        if any(compat.get(key) != "./mcp.json" for key in ("mcp", "mcpServers")):
            issues.append(".codex-plugin/plugin.json: expected mcp and mcpServers pointing to ./mcp.json")
        config = _read(root, "mcp.json", issues)
        if config.get("$schema") != "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json":
            issues.append("mcp.json: invalid Agent Plugins MCP schema")
        if _obj(config.get("mcpServers")).get("anvil") != {
            "type": "stdio", "command": "sh", "args": ["./scripts/run-mcp.sh"],
        }:
            issues.append("mcp.json: invalid Anvil stdio launcher")


def check_layout(root: Path, edition: str, *, release: bool = False) -> dict[str, Any]:
    """Check the selected layout and include cross-platform launchers for release builds."""
    issues: list[str] = []
    _required(root, _launchers(edition, release=release) + ["server/cli.py", "server/mcp_server.py"], issues)
    if edition != DESKTOP:
        _rules_and_skills(root, issues)
    if edition in (FULL, CLAUDE):
        _check_hooks(root, edition == CLAUDE, issues)
    if edition == FULL:
        _check_core(root, issues)
    elif edition == CLAUDE:
        _check_claude(root, issues)
    elif edition == DESKTOP:
        _check_desktop(root, issues)
    else:
        _check_openai(root, edition, issues)
    return {"pass": not issues, "issues": issues}
