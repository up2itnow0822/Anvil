"""Validate an extracted release bundle before writing distribution outputs."""
from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Iterable

from server import VERSION
from server.common import run_proc
from server.engines.doctor_layout import (
    CHATGPT, CLAUDE, CODEX, DESKTOP, HOOKS, TOOL_NAMES, check_layout, distribution,
)


RuntimeFingerprint = tuple[tuple[Path, bytes], ...]


def _runtime_imports(source: Path, modules: dict[Path, bytes]) -> Iterable[tuple[str, list[str]]]:
    tree = ast.parse(modules[source], filename=source.as_posix())
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.level:
            continue
        if node.level >= len(source.parts):
            raise ValueError(f"{source.as_posix()}:{node.lineno}: relative import outside the runtime package")
        package = source.parents[node.level - 1]
        module = package / node.module.replace(".", "/") if node.module else package
        if module / "__init__.py" in modules or (node.module and module.with_suffix(".py") in modules):
            yield ".".join(module.parts), [alias.name for alias in node.names]
            continue
        expected = module.with_suffix(".py") if node.module else module / "__init__.py"
        raise ValueError(f"Missing {expected.as_posix()} (imported by {source.as_posix()}:{node.lineno})")


_RUNTIME_PROBE = """\
import json
import sys

imports = json.load(sys.stdin)
sys.path.insert(0, sys.argv[1])
for name in ('server.cli', 'server.mcp_server', 'server.mcp_http', 'server.hook_engine'):
    module = __import__(name, fromlist=['main'])
    if not callable(getattr(module, 'main', None)):
        raise ImportError(f'{module.__file__}: missing callable main')
for name, symbols in imports:
    module = __import__(name, fromlist=symbols)
    for symbol in symbols:
        if symbol != '*' and not hasattr(module, symbol):
            raise ImportError(f'{module.__file__}: cannot import name {symbol!r}')
print('Anvil runtime imports passed')
"""


def _isolated_env(root: Path, home: Path) -> dict[str, str]:
    env = {key: str(home) for key in (
        "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR",
        "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "ANVIL_DATA_DIR", "PLUGIN_DATA",
    )}
    env.update({"PATH": "", "PLUGIN_ROOT": str(root)})
    if os.name == "nt":
        env["SystemRoot"] = os.environ["SystemRoot"]
    return env


def _probe_runtime(root: Path, imports: list[tuple[str, list[str]]]) -> None:
    with tempfile.TemporaryDirectory(dir=root.parent, prefix="import-probe-") as temp:
        command = [sys.executable, "-I", "-S", "-B", "-c", _RUNTIME_PROBE, str(root)]
        home = Path(temp)
        code, stdout, stderr = run_proc(
            command, cwd=home, timeout=10, env=_isolated_env(root, home), stdin_text=json.dumps(imports),
        )
    if code or stdout.strip() != "Anvil runtime imports passed":
        details = stderr.strip().splitlines()[-1:] or [f"exit {code}, no completion marker"]
        raise ValueError("Runtime import check failed: " + details[0].replace(str(root) + os.sep, ""))


def _validate_runtime(root: Path, verified: set[RuntimeFingerprint]) -> None:
    files = {path.relative_to(root): path.read_bytes() for path in sorted((root / "server").rglob("*")) if path.is_file()}
    fingerprint = tuple((path, hashlib.sha256(data).digest()) for path, data in files.items())
    if fingerprint in verified:
        return
    modules = {path: data for path, data in files.items() if path.suffix == ".py"}
    for initializer in (Path("server/__init__.py"), Path("server/engines/__init__.py")):
        if initializer not in modules:
            raise ValueError(f"Missing {initializer.as_posix()}")
    imports = [entry for source in modules for entry in _runtime_imports(source, modules)]
    _probe_runtime(root, imports)
    verified.add(fingerprint)


def _launcher_env(root: Path, home: Path, data: Path) -> dict[str, str]:
    env = _isolated_env(root, home)
    env.update({"ANVIL_PYTHON": sys.executable, "ANVIL_DATA_DIR": str(data), "PLUGIN_DATA": str(data)})
    # The outer doctor must not find host validators. Expose only POSIX utilities used by its launchers.
    commands = home / "bin"
    commands.mkdir(parents=True)
    if os.name != "nt":
        for name in ("dirname", "readlink"):
            utility = shutil.which(name, path="/usr/bin:/bin")
            if utility:
                (commands / name).symlink_to(utility)
    env["PATH"] = str(commands)
    return env


def _doctor_command(root: Path, edition: str) -> tuple[str, list[str]]:
    if os.name != "nt":
        return "bin/anvil via scripts/run-cli.sh and scripts/_find_python.sh", [str(root / "bin/anvil")]
    if edition in (CLAUDE, CODEX):
        cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        return "scripts/run-cli.cmd via scripts/run-python.cmd", [str(cmd), "/d", "/c", r"scripts\run-cli.cmd"]
    # Desktop and ChatGPT still ship the POSIX files but have no native Windows CLI shim.
    return "server/cli.py", [sys.executable, "-B", "-s", "-m", "server.cli"]


def _check_doctor(
    report: dict[str, Any], key: str, source: str, *, skipped: bool = False,
) -> dict[str, Any]:
    check = report.get(key)
    if (
        not isinstance(check, dict) or check.get("pass") is not True
        or check.get("skipped", False) is not skipped or (skipped and not check.get("detail"))
    ):
        raise ValueError(f"{source}: doctor {key} probe failed: {json.dumps(check)}")
    return check


def _verify_doctor(root: Path, edition: str, data: Path, env: dict[str, str]) -> None:
    cli, command = _doctor_command(root, edition)
    code, stdout, stderr = run_proc([*command, "doctor"], cwd=root, timeout=20, env=env, stdin_text="")
    try:
        report = json.loads(stdout)
    except (ValueError, RecursionError):
        report = None
    if not isinstance(report, dict):
        detail = stderr.strip().splitlines()[-1:] or [f"exit {code}, no valid JSON report"]
        raise ValueError(f"{cli}: doctor failed: {detail[0]}")
    if (report.get("distribution"), report.get("plugin_root"), report.get("data_dir")) != (
        edition, str(root), str(data),
    ):
        raise ValueError(f"{cli}: doctor did not identify the staged {edition} bundle and its disposable profile")
    _check_doctor(report, "invariants", cli)
    minimal = _check_doctor(report, "minimal_path", cli)
    if minimal.get("output") != f"anvil {VERSION}":
        raise ValueError(f"{cli}: doctor did not confirm anvil {VERSION}")

    _verify_probes(report, edition)
    if code != 0 or report.get("status") != "pass":
        raise ValueError(f"{cli}: doctor did not pass (exit {code}): {report.get('summary', report)}")


def _verify_probes(report: dict[str, Any], edition: str) -> None:
    native = ".cmd via scripts/run-python.cmd" if os.name == "nt" else ".sh"
    mcp_source = "server/mcp_server.py" if edition == DESKTOP else f"scripts/run-mcp{native}"
    mcp = _check_doctor(report, "mcp_handshake", mcp_source, skipped=edition == CHATGPT)
    if edition != CHATGPT and (
        mcp.get("tool_count") != len(TOOL_NAMES) or not isinstance(mcp.get("tool_names"), list)
        or sorted(mcp["tool_names"], key=str) != sorted(TOOL_NAMES)
    ):
        raise ValueError(f"{mcp_source}: doctor did not confirm all Anvil MCP tools")
    _verify_hooks(report, edition, f"scripts/run-hook{native}")


def _verify_hooks(report: dict[str, Any], edition: str, hook_source: str) -> None:
    hooks = _check_doctor(report, "hooks_contract", hook_source, skipped=edition != CLAUDE)
    if edition == CLAUDE:
        cases = hooks.get("cases")
        events = [
            case.get("event") for case in cases if isinstance(case, dict) and case.get("pass") is True
        ] if isinstance(cases, list) else []
        expected = [event for event in HOOKS.values() if event != "pre-invocation"]
        if len(events) != len(expected) or any(events.count(event) != 1 for event in expected):
            raise ValueError(f"{hook_source}: doctor did not confirm all Claude hook events")


def _verify_launchers(root: Path, edition: str) -> None:
    home = root.parent / "profile"
    data = home / "data"
    env = _launcher_env(root, home, data)
    _verify_doctor(root, edition, data, env)
    if os.name != "nt" and edition != CHATGPT:
        name = "scripts/run-mcp-http.sh"
        code, out, err = run_proc(
            [str(root / name), "--help"], cwd=root, timeout=10, env=env, stdin_text="",
        )
        if code or "Anvil Streamable HTTP MCP server" not in out or "--port" not in out:
            detail = err.strip() or f"exit {code}, missing Anvil HTTP help"
            raise ValueError(f"{name}: HTTP help probe failed: {detail}")


def validate_archive(path: Path, edition: str, verified: set[RuntimeFingerprint]) -> None:
    with tempfile.TemporaryDirectory(dir=path.parent, prefix="validate-") as temp:
        root = Path(temp).resolve() / "bundle"
        with zipfile.ZipFile(path) as archive:
            for entry in archive.infolist():
                extracted = archive.extract(entry, root)
                if os.name != "nt" and not entry.is_dir():
                    Path(extracted).chmod((entry.external_attr >> 16) & 0o777)
        layout = check_layout(root, edition, release=True)
        if not layout["pass"]:
            raise ValueError(f"{path.name}: " + "; ".join(layout["issues"]))
        if distribution(root) != edition:
            raise ValueError(f"{path.name}: expected {edition} layout")
        try:
            _validate_runtime(root, verified)
            _verify_launchers(root, edition)
        except (SyntaxError, ValueError) as exc:
            raise ValueError(f"{path.name}: {exc}") from exc
