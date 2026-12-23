"""Standalone CLI mirroring all 8 Anvil MCP tools plus hook dispatcher."""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Dict, List, Optional

from . import VERSION
from .common import resolve_data_dir
from .hook_engine import run_hook_cli
from .mcp_http import main as run_mcp_http_cli
from .mcp_server import dispatch_tool
from .tool_inputs import ACTION_REQUIREMENTS, TOOL_SPECS


def _print_json(data: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(data, indent=2, default=str) + "\n")


ALIASES = {"version": "--set-version", "command": "--cmd-args", "smoke_command": "--smoke-cmd"}
NEGATIVE_FLAGS = {"include_tier1": "--no-tier1", "require_clean_git": "--allow-dirty"}
COMMANDS = {ALIASES[key]: key for key in ("command", "smoke_command")}


def _flag(key: str) -> str:
    return ALIASES.get(key, "--" + key.replace("_", "-"))


def _json_object(raw: str) -> dict:
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise argparse.ArgumentTypeError("expected a JSON object") from exc
    if not isinstance(value, dict):
        raise argparse.ArgumentTypeError("expected a JSON object")
    return value


def _add_boolean(parser: argparse.ArgumentParser, key: str, flag: str, help_text: str) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(flag, dest=key, action="store_true", default=argparse.SUPPRESS, help=help_text)
    negative = NEGATIVE_FLAGS.get(key, "--no-" + flag[2:])
    group.add_argument(negative, dest=key, action="store_false", default=argparse.SUPPRESS)


def _add_option(parser: argparse.ArgumentParser, key: str, field: dict) -> None:
    flag = _flag(key)
    help_text = field.get("description", "")
    kind = field["type"]
    if kind == "boolean":
        _add_boolean(parser, key, flag, help_text)
        return
    options: Dict[str, Any] = {"dest": key, "default": argparse.SUPPRESS, "help": help_text}
    if flag in COMMANDS:
        options.update(nargs=argparse.REMAINDER, help="Pass the remaining arguments to the child process")
    elif kind == "array":
        options.update(nargs="*", action="extend")
    elif kind == "object":
        options.update(type=_json_object, metavar="JSON")
    elif kind == "integer":
        options["type"] = int
    elif "enum" in field:
        options["choices"] = field["enum"]
        if key == "outcome":
            options["type"] = lambda value: value.strip().upper()
    parser.add_argument(flag, **options)


def _add_tool(sub: Any, common: argparse.ArgumentParser, tool: dict) -> None:
    command = tool["name"].removeprefix("anvil_")
    requirements = ACTION_REQUIREMENTS.get(tool["name"], {})
    epilog = None
    if requirements:
        lines = [f"  {action}  {' '.join(map(_flag, keys))}" for action, keys in requirements.items()]
        epilog = "Required flags by action\n" + "\n".join(lines)
    parser = sub.add_parser(
        command, parents=[common], allow_abbrev=False, help=tool["description"],
        epilog=epilog, formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    schema = tool["inputSchema"]
    for key, field in schema["properties"].items():
        if key == "action":
            options = {} if key in schema.get("required", []) else {"nargs": "?", "default": field["default"]}
            parser.add_argument("action", choices=field["enum"], **options)
        elif key != "cwd":
            _add_option(parser, key, field)


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--data-dir", default=argparse.SUPPRESS, help="Override persistent data directory")
    common.add_argument("--cwd", default=argparse.SUPPRESS, help="Target repository directory")

    parser = argparse.ArgumentParser(prog="anvil", description="Anvil deterministic engineering CLI",
                                     parents=[common], allow_abbrev=False)
    parser.add_argument("--version", dest="show_version", action="store_true", help="Print version and exit")
    sub = parser.add_subparsers(dest="cmd")
    for tool in TOOL_SPECS:
        _add_tool(sub, common, tool)

    p_hook = sub.add_parser("hook", parents=[common], help="Internal lifecycle hook entrypoint")
    p_hook.add_argument("event", choices=("session-start", "pre-invocation", "pre-tool-use", "post-tool-use", "stop"))
    p_hook.add_argument("--platform", choices=("antigravity", "claude", "cursor"), default="antigravity")

    p_http = sub.add_parser("mcp-http", parents=[common], help="Start Streamable HTTP MCP bridge for remote ChatGPT/Claude connectors")
    p_http.add_argument("--host", default="127.0.0.1")
    p_http.add_argument("--port", type=int, default=8765)
    return parser


def _parent_args(parser: argparse.ArgumentParser, argv: List[str]) -> argparse.Namespace:
    # Older argparse strips even an explicitly quoted --option=--. NUL cannot
    # occur in a process argument, so it can stand in for that literal value.
    encoded = [arg[:-2] + "\0" if arg.partition("=")[2] == "--" else arg for arg in argv]
    ns = parser.parse_args(encoded)
    for key, value in vars(ns).items():
        if value == "\0":
            setattr(ns, key, "--")
        elif isinstance(value, list):
            setattr(ns, key, ["--" if item == "\0" else item for item in value])
    return ns


def _parse_args(parser: argparse.ArgumentParser, argv: List[str]) -> argparse.Namespace:
    # argparse treats a literal "--" as its own separator even after REMAINDER.
    # Give it only the parent flags and leave the child's argument vector intact.
    for index, token in enumerate(argv):
        flag, equals, first = token.partition("=")
        if flag in COMMANDS:
            ns = _parent_args(parser, argv[:index] + [flag])
            child = ([first] if equals else []) + argv[index + 1:]
            setattr(ns, COMMANDS[flag], child[1:] if child[:1] == ["--"] else child)
            return ns
    return _parent_args(parser, argv)


def _dispatch_args(ns: argparse.Namespace) -> tuple[str, Dict[str, Any]]:
    args = {key: value for key, value in vars(ns).items() if key not in ("cmd", "data_dir", "show_version")}
    return "anvil_" + ns.cmd, args


def main(argv: Optional[List[str]] = None) -> int:
    parser = _build_parser()
    ns = _parse_args(parser, sys.argv[1:] if argv is None else argv)
    if ns.show_version:
        sys.stdout.write(f"anvil {VERSION}\n")
        return 0
    if not ns.cmd:
        parser.print_help()
        return 0
    data_path = getattr(ns, "data_dir", None)
    if ns.cmd == "hook":
        return run_hook_cli(ns.event, ns.platform)
    if ns.cmd == "mcp-http":
        http_argv = ["--host", ns.host, "--port", str(ns.port)]
        if data_path:
            http_argv.extend(["--data-dir", data_path])
        return run_mcp_http_cli(http_argv)

    data_dir = resolve_data_dir(data_path)
    tname, targs = _dispatch_args(ns)
    res = dispatch_tool(tname, targs, data_dir)
    _print_json(res)
    return 1 if res.get("status") in ("fail", "error") else 0


if __name__ == "__main__":
    raise SystemExit(main())
