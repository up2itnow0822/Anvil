"""Exercise Anvil's local installation through a real, isolated Claude Code CLI."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from string import Template


ROOT = Path(__file__).resolve().parents[1]
PLUGIN_MANIFEST = ".claude-plugin/plugin.json"
SKILLS = {
    "anvil-build", "anvil-doctor", "anvil-maintain", "anvil-market", "anvil-plan", "anvil-relay",
    "anvil-research", "anvil-review", "anvil-ship", "anvil-uat", "anvil-ue",
}
AGENTS = {"anvil-code-critic", "anvil-scout", "anvil-security-auditor"}
HOOKS = {"SessionStart", "PreToolUse", "PostToolUse", "Stop"}


class ClaudeInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        binary = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
        if not binary or not Path(binary).is_absolute():
            self.fail("Set CLAUDE_BIN to an absolute Claude Code path or put it on PATH")
        self.claude = str(Path(binary).resolve())
        self.assertTrue(os.access(self.claude, os.X_OK), f"Claude Code is not executable: {self.claude}")

        temp = tempfile.TemporaryDirectory(prefix="anvil-claude-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        home = root / "home"
        self.config = home / ".claude"
        self.config.mkdir(parents=True)
        self.cwd = root / "project"
        self.cwd.mkdir()
        self.market = root / "Anvil for Claude Code"
        self.env = {
            "HOME": str(home),
            "CLAUDE_CONFIG_DIR": str(self.config),
            "PATH": os.environ.get("PATH", os.defpath),
            "TERM": "dumb",
            "NO_COLOR": "1",
            "CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL": "1",
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
            "DISABLE_ERROR_REPORTING": "1",
            "DISABLE_TELEMETRY": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "",
            "ANVIL_PYTHON": sys.executable,
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def run_command(self, *args: str, input_text: str = "", timeout: int = 45) -> str:
        result = subprocess.run(
            args, input=input_text, cwd=self.cwd, env=self.env, capture_output=True, text=True, timeout=timeout,
        )
        self.assertEqual(result.returncode, 0, f"{args!r}\n{result.stdout}\n{result.stderr}")
        return result.stdout

    def cli(self, *args: str) -> str:
        return self.run_command(self.claude, "--setting-sources", "user", *args)

    def unpack_marketplace(self) -> str:
        out = self.market.parent / "dist"
        built = json.loads(self.run_command(sys.executable, str(ROOT / "scripts/build-dist.py"), "--out-dir", str(out)))
        version = built["version"]
        archive = out / f"anvil-claude-plugin-v{version}.zip"
        self.run_command("unzip", "-q", str(archive), "-d", str(self.market))
        return version

    def check_cache(self, cache: Path, version: str) -> None:
        self.assertTrue(cache.is_relative_to(self.config / "plugins" / "cache"), str(cache))
        self.assertEqual((cache / PLUGIN_MANIFEST).read_bytes(), (self.market / PLUGIN_MANIFEST).read_bytes())
        inventory = self.cli("plugin", "validate", str(cache))
        for names, label, prefix in ((SKILLS, "skills", "anvil:"), (AGENTS, "agents", "anvil:"), (HOOKS, "hooks", "")):
            for name in sorted(names):
                self.assertRegex(inventory, rf"\b{label}: {prefix}{name}(?=\s|$)")
        self.assertEqual(self.run_command(str(cache / "bin" / "anvil"), "--version").strip(), f"anvil {version}")

    def check_mcp(self, cache: Path, launch: dict, version: str) -> None:
        data = self.cwd / "mcp-state"
        values = {"CLAUDE_PLUGIN_ROOT": str(cache), "CLAUDE_PLUGIN_DATA": str(data)}
        args = [Template(arg).substitute(values) for arg in launch["args"]]
        messages = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "anvil-install-test", "version": "1.0.0"},
            }},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        ]
        request = "".join(json.dumps(message) + "\n" for message in messages)
        output = self.run_command(launch["command"], *args, input_text=request)
        replies = {reply["id"]: reply["result"] for reply in map(json.loads, output.splitlines())}
        self.assertEqual(replies[1]["serverInfo"]["version"], version)
        self.assertEqual(len(replies[2]["tools"]), 8)

    def check_doctor(self, cache: Path, edition: str) -> None:
        data = self.cwd / "doctor-state"
        report = json.loads(self.run_command(str(cache / "bin" / "anvil"), "doctor", "--data-dir", str(data)))
        self.assertEqual((report["status"], report.get("distribution")), ("pass", edition), report)
        self.assertEqual(Path(report["plugin_root"]).resolve(), cache)
        self.assertEqual(Path(report["data_dir"]).resolve(), data)
        self.assertTrue(report["invariants"]["pass"], report)
        self.assertTrue(report["minimal_path"]["pass"], report)
        self.assertTrue(report["mcp_handshake"]["pass"], report)
        self.assertEqual(report["mcp_handshake"]["tool_count"], 8)
        hooks = report["hooks_contract"]
        self.assertFalse(hooks.get("skipped"), hooks)
        self.assertTrue(hooks["pass"], report)
        self.assertIn("session-start", {case["event"] for case in hooks["cases"]}, hooks)
        self.assertTrue(all(case["pass"] for case in hooks["cases"]), hooks)

    def test_local_marketplace_install_and_uninstall(self) -> None:
        """REQ-025: Install directly from the shipped Claude Code archive."""
        version = self.unpack_marketplace()
        self.check_marketplace(version, "claude-plugin")

    def test_checkout_marketplace_install_and_uninstall(self) -> None:
        """Keep the repository installation path covered alongside the archive."""
        self.market = ROOT
        manifest = json.loads((ROOT / PLUGIN_MANIFEST).read_text(encoding="utf-8"))
        self.check_marketplace(manifest["version"], "full")

    def check_marketplace(self, version: str, edition: str) -> None:
        manifest = json.loads((self.market / PLUGIN_MANIFEST).read_text(encoding="utf-8"))
        self.assertEqual(version, manifest["version"])
        market = "anvil-marketplace"
        plugin_id = f"anvil@{market}"
        print(self.cli("--version").strip(), flush=True)
        self.assertEqual(json.loads(self.cli("plugin", "marketplace", "list", "--json")), [])

        self.cli("plugin", "marketplace", "add", str(self.market), "--scope", "user")
        registered, = json.loads(self.cli("plugin", "marketplace", "list", "--json"))
        self.assertEqual((registered["name"], registered["source"]), (market, "directory"))
        self.assertEqual(Path(registered["path"]).resolve(), self.market)
        before = json.loads(self.cli("plugin", "list", "--available", "--json"))
        builtins = [entry["id"] for entry in before["installed"]]
        self.assertTrue(all(identifier.endswith("@builtin") for identifier in builtins), builtins)
        entry, = (entry for entry in before["available"] if not entry["pluginId"].endswith("@builtin"))
        self.assertEqual((entry["pluginId"], entry["version"]), (plugin_id, version))

        self.cli("plugin", "install", plugin_id, "--scope", "user")
        plugins = json.loads(self.cli("plugin", "list", "--json"))
        self.assertCountEqual([entry["id"] for entry in plugins], [*builtins, plugin_id])
        installed, = (entry for entry in plugins if entry["id"] == plugin_id)
        self.assertEqual((installed["id"], installed["version"], installed["scope"]), (plugin_id, version, "user"))
        self.assertIs(installed["enabled"], True)
        self.assertFalse(installed.get("errors"), installed)
        cache = Path(installed["installPath"]).resolve()
        self.check_cache(cache, version)
        launch = installed["mcpServers"]["anvil"]
        declared = json.loads((cache / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["anvil"]
        self.assertEqual(launch, declared)
        self.check_mcp(cache, launch, version)
        self.check_doctor(cache, edition)

        self.cli("plugin", "uninstall", plugin_id, "--scope", "user")
        remaining = json.loads(self.cli("plugin", "list", "--json"))
        self.assertCountEqual([entry["id"] for entry in remaining], builtins)
        self.cli("plugin", "marketplace", "remove", market)
        self.assertEqual(json.loads(self.cli("plugin", "marketplace", "list", "--json")), [])
        self.assertTrue(self.market.is_dir())


if __name__ == "__main__":
    unittest.main()
