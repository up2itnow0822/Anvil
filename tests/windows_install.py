"""Exercise the Windows installer and installed host adapters on native Windows (REQ-030)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import suppress
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
HOST_PATHS = {
    "antigravity": (".gemini/config/plugins/anvil", ".gemini/antigravity/plugin_data/anvil"),
    "claude": (".claude/plugins/local/anvil", ".claude/plugin_data/anvil"),
    "cursor": (".cursor/plugins/anvil", ".cursor/plugin_data/anvil"),
}
HOST_CONFIGS = {
    "antigravity": ("mcp_config.json", "core", "hooks.json"),
    "claude": (".mcp.json", "anvil", "hooks/hooks.json"),
    "cursor": ("mcp.json", "anvil", "platform/cursor/hooks.json"),
}
HOOK_EVENTS = {
    "antigravity": ("session-start", "pre-invocation", "pre-tool-use", "post-tool-use", "stop"),
    "claude": ("session-start", "pre-tool-use", "post-tool-use", "stop"),
    "cursor": ("pre-tool-use", "post-tool-use"),
}
TOOLS = {
    "anvil_map", "anvil_quality", "anvil_security", "anvil_uat", "anvil_ship",
    "anvil_market", "anvil_state", "anvil_doctor",
}
PROTOCOL_VERSION = "2025-06-18"
FEEDBACK_TITLE = "Feedback retained across Windows upgrade"
HANDOFF_CONTENT = "Resume the Windows installation check."


def read_config(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


class WindowsInstallTests(unittest.TestCase):
    def setUp(self) -> None:
        pwsh = shutil.which("pwsh.exe")
        if pwsh is None:
            self.fail("PowerShell 7 (pwsh.exe) is required on PATH")
        self.pwsh = pwsh
        system_root = Path(os.environ["SystemRoot"])
        self.system_bin = system_root / "System32"
        self.cmd = str(self.system_bin / "cmd.exe")
        temp = tempfile.TemporaryDirectory(prefix="anvil Windows integration ")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.home = root / "profile with spaces"
        self.project = root / "workspace with spaces"
        scratch = root / "subprocess temp"
        appdata = self.home / "AppData" / "Roaming"
        local_appdata = self.home / "AppData" / "Local"
        for directory in (self.project, scratch, appdata, local_appdata):
            directory.mkdir(parents=True)
        (self.project / ".anvil.json").write_text('{"hostContext": false}', encoding="utf-8")
        home_drive, home_path = os.path.splitdrive(str(self.home))
        self.env = {
            "SystemRoot": str(system_root),
            "WINDIR": str(system_root),
            "COMSPEC": self.cmd,
            "PATH": os.pathsep.join((str(Path(sys.executable).parent), str(self.system_bin))),
            "PATHEXT": ".COM;.EXE;.BAT;.CMD",
            "HOME": str(self.home),
            "USERPROFILE": str(self.home),
            "HOMEDRIVE": home_drive,
            "HOMEPATH": home_path,
            "APPDATA": str(appdata),
            "LOCALAPPDATA": str(local_appdata),
            "TEMP": str(scratch),
            "TMP": str(scratch),
            "ANVIL_PYTHON": sys.executable,
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def _run(
        self, command: str | list[str], label: str, *, input_text: str = "",
        env: dict[str, str] | None = None, timeout: int = 30, expected_exit: int = 0,
    ) -> str:
        child_env = self.env if env is None else env
        with subprocess.Popen(
            command, cwd=self.project, env=child_env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
        ) as child:
            try:
                stdout, stderr = child.communicate(input_text, timeout=timeout)
            except subprocess.TimeoutExpired:
                with suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run(
                        [str(self.system_bin / "taskkill.exe"), "/PID", str(child.pid), "/T", "/F"],
                        env=self.env, capture_output=True, timeout=5, check=False,
                    )
                if child.poll() is None:
                    child.kill()
                self.fail(f"{label} timed out after {timeout}s: {command!r}")
            self.assertEqual(
                child.returncode, expected_exit, f"{label}: {command!r}\nstdout:\n{stdout}\nstderr:\n{stderr}",
            )
            return stdout

    def _install(self, target: str, action: str, *, source: Path = REPO_ROOT, expected_exit: int = 0) -> str:
        return self._run(
            [self.pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
             str(source / "scripts" / "install.ps1"), "-Target", target, "-Action", action],
            f"{target} {action}", timeout=90, expected_exit=expected_exit,
        )

    def _doctor(self, target: str, dest: Path, data: Path, *, via_mcp: bool = False) -> None:
        if via_mcp:
            (report,) = self._mcp(target, dest, {}, tool="anvil_doctor")
        else:
            report = json.loads(self._install(target, "doctor"))
        self.assertEqual(report["status"], "pass", report)
        self.assertEqual((report["distribution"], report["host"]), ("full", target), report)
        self.assertEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
        self.assertEqual(Path(report["data_dir"]).resolve(), data.resolve())
        self.assertTrue(report["invariants"]["pass"], report)
        self.assertTrue(report["mcp_handshake"]["pass"], report)
        self.assertEqual(report["mcp_handshake"]["tool_count"], len(TOOLS))
        self.assertCountEqual(report["mcp_handshake"]["tool_names"], TOOLS)
        self.assertTrue(report["hooks_contract"]["pass"], report)
        cases = report["hooks_contract"]["cases"]
        self.assertCountEqual([case["event"] for case in cases], HOOK_EVENTS[target])
        for case in cases:
            self.assertTrue(case["pass"], case)
            denied = target == "claude" and case["event"] == "pre-tool-use"
            self.assertEqual(case["exit_code"], 2 if denied else 0, case)
        self.assertEqual(report["sqlite_health"]["quick_check"], "ok")

    def _reject_damaged_config(self, target: str, dest: Path, relative: str, damaged: bytes) -> None:
        path = dest / relative
        original = path.read_bytes()
        self.assertNotEqual(original, damaged)
        try:
            path.write_bytes(damaged)
            report = json.loads(self._install(target, "doctor", expected_exit=1))
            self.assertEqual(report["status"], "fail", report)
            self.assertEqual((report["distribution"], report["host"]), ("full", target), report)
            self.assertEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
            self.assertFalse(report["invariants"]["pass"], report)
            issues = "\n".join(report["invariants"]["issues"]).replace("\\", "/")
            self.assertIn(relative, issues, report)
            self.assertEqual(path.read_bytes(), damaged)
        finally:
            path.write_bytes(original)

    def _check_host_diagnostics(self, target: str, dest: Path, data: Path) -> None:
        mcp_path, server, hooks_path = HOST_CONFIGS[target]
        config = read_config(dest / mcp_path)
        args = config["mcpServers"][server]["args"]
        self.assertEqual(args[-2], "--data-dir")
        self.assertEqual(Path(args[-1]).resolve(), data.resolve())
        wrong_data = self.home / "wrong host data"
        args[-1] = str(wrong_data)
        self._reject_damaged_config(target, dest, mcp_path, json.dumps(config).encode("utf-8"))
        self.assertFalse(wrong_data.exists())
        self._doctor(target, dest, data)

        hooks = (dest / hooks_path).read_bytes()
        self._reject_damaged_config(target, dest, hooks_path, hooks.replace(b"run-hook.cmd", b"missing-hook.cmd", 1))
        self._doctor(target, dest, data)

    def _check_direct_cli(self, target: str, dest: Path, data: Path) -> None:
        launcher = dest / "scripts" / "run-cli.cmd"
        command = f'"{self.cmd}" /d /s /c ""{launcher}" doctor"'
        alternate = self.home / "alternate data"
        for expected, env in ((data, self.env), (alternate, dict(self.env, ANVIL_DATA_DIR=str(alternate)))):
            report = json.loads(self._run(command, f"{target} direct CLI doctor", env=env))
            self.assertEqual((report["status"], report["host"]), ("pass", target), report)
            self.assertEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
            self.assertEqual(Path(report["data_dir"]).resolve(), expected.resolve())

    def _reject_missing_install(self, target: str, dest: Path) -> None:
        report = json.loads(self._install(target, "doctor", expected_exit=1))
        self.assertEqual(report["status"], "fail", report)
        self.assertEqual(report["host"], target)
        self.assertEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
        issues = report.get("invariants", {}).get("issues", [])
        detail = "\n".join([report.get("error", ""), *issues])
        self.assertRegex(detail.lower(), r"missing|not installed|not found|does not exist", report)
        self.assertFalse(dest.exists())

    def _mcp_config(self, target: str, dest: Path) -> dict[str, Any]:
        if target == "antigravity":
            return read_config(dest / "mcp_config.json")["mcpServers"]["core"]
        if target == "claude":
            return read_config(dest / ".mcp.json")["mcpServers"]["anvil"]
        manifest = read_config(dest / ".cursor-plugin" / "plugin.json")
        return read_config(dest / manifest["mcpServers"])["mcpServers"]["anvil"]

    def _mcp(
        self, target: str, dest: Path, *actions: dict[str, Any], tool: str = "anvil_state",
    ) -> list[dict[str, Any]]:
        config = self._mcp_config(target, dest)
        env = dict(self.env, **config.get("env", {}))
        requests = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": PROTOCOL_VERSION, "capabilities": {},
                "clientInfo": {"name": "anvil-windows-ci", "version": "1"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
        ]
        for request_id, arguments in enumerate(actions, 3):
            requests.append({
                "id": request_id, "method": "tools/call", "params": {
                    "name": tool, "arguments": dict(arguments, cwd=str(self.project)),
                },
            })
        input_text = "".join(json.dumps(dict(message, jsonrpc="2.0")) + "\n" for message in requests)
        stdout = self._run(
            [config["command"], *config["args"]], f"{target} installed MCP", input_text=input_text, env=env,
        )
        try:
            frames = [json.loads(line) for line in stdout.splitlines()]
        except json.JSONDecodeError as exc:
            self.fail(f"{target} MCP sent invalid NDJSON: {exc}\n{stdout}")
        self.assertEqual([frame.get("id") for frame in frames], list(range(1, len(actions) + 3)), frames)
        self.assertTrue(all(frame.get("jsonrpc") == "2.0" and "result" in frame for frame in frames), frames)
        self.assertEqual(frames[0]["result"]["protocolVersion"], PROTOCOL_VERSION)
        tool_names = [tool["name"] for tool in frames[1]["result"]["tools"]]
        self.assertCountEqual(tool_names, TOOLS)
        results = [frame["result"] for frame in frames[2:]]
        self.assertTrue(all(result.get("isError") is False for result in results), results)
        return [result["structuredContent"] for result in results]

    def _hook_case(self, target: str, dest: Path) -> tuple[str, dict[str, Any], dict[str, Any]]:
        context = f"[anvil] Pending context-relay handoff:\n{HANDOFF_CONTENT}"
        cwd = str(self.project)
        if target == "antigravity":
            hooks = read_config(dest / "hooks.json")["anvil-hooks"]
            self.assertTrue(hooks["enabled"])
            return (
                hooks["SessionStart"][0]["command"],
                {"conversationId": "windows-ci", "cwd": cwd, "hookEventName": "SessionStart"},
                {"injectSteps": [{"systemMessage": {"systemMessage": context}}]},
            )
        manifest = read_config(dest / f".{target}-plugin" / "plugin.json")
        hooks = read_config(dest / manifest["hooks"])["hooks"]
        if target == "claude":
            entry = hooks["SessionStart"][0]["hooks"][0]
            self.assertEqual(entry["shell"], "powershell")
            return (
                entry["command"],
                {"session_id": "windows-ci", "cwd": cwd, "hook_event_name": "SessionStart",
                 "source": "startup", "transcript_path": str(self.project / "transcript.jsonl")},
                {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": context}},
            )
        return (
            hooks["beforeShellExecution"][0]["command"],
            {"command": "git push --force origin main", "cwd": cwd, "hook_event_name": "beforeShellExecution"},
            {"permission": "deny"},
        )

    def _exercise_hook(self, target: str, dest: Path) -> None:
        command, payload, expected = self._hook_case(target, dest)
        launcher = str(dest / "scripts" / "run-hook.cmd")
        self.assertIn(launcher.casefold(), command.replace("/", "\\").casefold())
        if target == "antigravity":
            argv: str | list[str] = f'"{self.cmd}" /d /s /c "{command}"'
        else:
            if target == "cursor":
                command = "$input | " + command
            argv = [self.pwsh, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command]
        stdout = self._run(
            argv, f"{target} installed hook", input_text=json.dumps(payload) + "\n",
        )
        response = json.loads(stdout)
        if target == "cursor":
            self.assertTrue(response["userMessage"])
            self.assertEqual(response["permission"], expected["permission"])
        else:
            self.assertEqual(response, expected)

    def _copy_source(self, name: str) -> Path:
        return shutil.copytree(
            REPO_ROOT, self.project.parent / name, ignore=shutil.ignore_patterns(
                ".git", "__pycache__", ".pytest_cache", ".ruff_cache", "dist", "evidence", "node_modules",
            ),
        )

    def _source_with_generated_outputs(self) -> tuple[Path, dict[Path, bytes]]:
        source = self._copy_source("source with generated outputs")
        build = self._run([sys.executable, "-B", str(source / "scripts/build-dist.py")], "build installer fixture")
        self.assertEqual(len(json.loads(build)["artifacts"]), 5)
        dependency = source / "tests/analyzers/node_modules/dependency/index.js"
        for path in (dependency, source / "assets/dist/keep.txt", source / "assets/node_modules/keep.txt"):
            path.parent.mkdir(parents=True)
            path.write_bytes(path.name.encode())
        return source, {path: path.read_bytes() for path in [*(source / "dist").iterdir(), dependency]}

    def _check_generated_outputs(self, dest: Path, source: Path, generated: dict[Path, bytes]) -> None:
        omitted = ("dist", "tests/analyzers/node_modules")
        self.assertEqual([path for path in omitted if (dest / path).exists()], [])
        for path in ("assets/dist/keep.txt", "assets/node_modules/keep.txt", "tests/analyzers/package-lock.json"):
            self.assertEqual((dest / path).read_bytes(), (source / path).read_bytes(), path)
        self.assertEqual({path: path.read_bytes() for path in generated}, generated)

    def _reject_incomplete_antigravity_upgrade(self, dest: Path, retained: tuple[Path, ...]) -> None:
        source = self._copy_source("incomplete source")
        rule_path = Path("rules") / "AGENTS.md"
        cli = Path("server") / "cli.py"
        before = {path: path.read_bytes() for path in (dest / rule_path, dest / cli, *retained)}

        # An empty Python module exits zero but cannot diagnose an installed or staged bundle.
        try:
            (dest / cli).write_bytes(b"")
            report = json.loads(self._install("antigravity", "doctor", expected_exit=1))
            self.assertEqual(report["status"], "fail", report)
            self.assertEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
            self.assertIn("server/cli.py", report["error"])
        finally:
            (dest / cli).write_bytes(before[dest / cli])

        (source / cli).write_bytes(b"")
        report = json.loads(self._install("antigravity", "upgrade", source=source, expected_exit=1))
        self.assertEqual(report["status"], "fail", report)
        self.assertNotEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
        self.assertIn("server/cli.py", report["error"])
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(list(dest.parent.iterdir()), [dest])

        (source / cli).write_bytes(before[dest / cli])
        (source / rule_path).unlink()
        report = json.loads(self._install("antigravity", "upgrade", source=source, expected_exit=1))
        self.assertEqual(report["status"], "fail", report)
        self.assertIn("Missing rules/AGENTS.md", report["invariants"]["issues"])
        self.assertNotEqual(Path(report["plugin_root"]).resolve(), dest.resolve())
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        self.assertEqual(list(dest.parent.iterdir()), [dest])
        (feedback,) = self._mcp("antigravity", dest, {"action": "feedback_list"})
        self.assertEqual([item["title"] for item in feedback["items"]], [FEEDBACK_TITLE])

    def _large_map(self, target: str, dest: Path) -> tuple[str, list[str]]:
        # The installed server owns the saved file. The client only needs its ID.
        folder = self.project / "Library"
        folder.mkdir()
        paths = []
        for number in range(48):
            module = folder / f"Book{number}.lean"
            module.write_text(f"def publicationYearForBook{number} : Nat := 2026\n", encoding="utf-8")
            paths.append(f"Library/{module.name}")
        preview, = self._mcp(target, dest, {"max_files": len(paths), "focus": "Library/"}, tool="anvil_map")
        return preview["result_id"], paths

    def _read_map(self, target: str, dest: Path, result_id: str, paths: list[str]) -> None:
        chunks = []
        offset = 0
        while True:
            page, = self._mcp(target, dest, {"action": "result_read", "result_id": result_id, "offset": offset})
            self.assertEqual(page["offset"], offset)
            self.assertTrue(page["chunk"])
            chunks.append(page["chunk"])
            offset += len(page["chunk"])
            if page["next_offset"] is None:
                self.assertEqual(offset, page["total_bytes"])
                break
            self.assertEqual(page["next_offset"], offset)
            self.assertLess(offset, page["total_bytes"])
        self.assertGreater(len(chunks), 1)
        self.assertCountEqual([row["file"] for row in json.loads("".join(chunks))["map"]], paths)

    def _lifecycle(self, target: str, source: Path = REPO_ROOT, generated: dict[Path, bytes] | None = None) -> None:
        install_rel, data_rel = HOST_PATHS[target]
        dest, data = self.home / install_rel, self.home / data_rel
        self._install(target.capitalize(), "install", source=source)
        self.assertTrue(dest.is_dir(), dest)
        self.assertTrue(data.is_dir(), data)
        if generated is not None:
            with self.subTest(action="install"):
                self._check_generated_outputs(dest, source, generated)
        marker = data / "keep during upgrade.txt"
        marker.write_text("retain this file", encoding="utf-8")
        old_bundle = dest / "previous bundle only.txt"
        old_bundle.write_text("replace this file", encoding="utf-8")

        state = data / "state.sqlite"
        handoff = [{"action": "handoff_save", "content": HANDOFF_CONTENT}] if target != "cursor" else []
        status, feedback, *_ = self._mcp(
            target, dest, {"action": "status"},
            {"action": "feedback_add", "title": FEEDBACK_TITLE}, *handoff,
        )
        self.assertEqual(Path(status["db_path"]).resolve(), state.resolve())
        self.assertEqual(feedback["title"], FEEDBACK_TITLE)
        self._exercise_hook(target, dest)
        self._doctor(target, dest, data)
        self._doctor(target, dest, data, via_mcp=True)
        self._check_direct_cli(target, dest, data)
        self._check_host_diagnostics(target, dest, data)
        if target == "antigravity":
            self._reject_incomplete_antigravity_upgrade(dest, (old_bundle, state, marker))

        saved_map = self._large_map(target, dest)
        self._install(target, "upgrade", source=source)
        self._read_map(target, dest, *saved_map)
        if generated is not None:
            with self.subTest(action="upgrade"):
                self._check_generated_outputs(dest, source, generated)
        self.assertFalse(old_bundle.exists(), old_bundle)
        self.assertEqual(marker.read_text(encoding="utf-8"), "retain this file")
        feedback_list, *_ = self._mcp(target, dest, {"action": "feedback_list"}, *handoff)
        self.assertEqual([item["title"] for item in feedback_list["items"]], [FEEDBACK_TITLE])
        self._exercise_hook(target, dest)
        self._doctor(target, dest, data)

        state_before_uninstall = state.read_bytes()
        self._install(target, "uninstall")
        self.assertFalse(dest.exists(), dest)
        self._reject_missing_install(target, dest)
        self.assertEqual(marker.read_text(encoding="utf-8"), "retain this file")
        self.assertEqual(state.read_bytes(), state_before_uninstall)

    def test_antigravity(self) -> None:
        self._lifecycle("antigravity", *self._source_with_generated_outputs())

    def test_claude(self) -> None:
        self._lifecycle("claude")

    def test_cursor(self) -> None:
        self._lifecycle("cursor")


if __name__ == "__main__":
    if sys.platform != "win32":
        sys.exit("tests/windows_install.py requires native Windows and PowerShell 7.")
    unittest.main(verbosity=2)
