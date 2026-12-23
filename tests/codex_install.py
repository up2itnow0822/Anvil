"""Install the packaged plugin and ask a real Codex app server what it loaded."""
from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
MARKET = "anvil-local"
PLUGIN = f"anvil@{MARKET}"
TOOLS = {f"anvil_{name}" for name in ("map", "quality", "security", "uat", "ship", "market", "state", "doctor")}


def rpc(process: subprocess.Popen, request_id: int, method: str, **params: Any) -> dict:
    """Keep stdin open through discovery and ignore unrelated status notifications."""
    if process.stdin is None or process.stdout is None:
        raise RuntimeError("Codex discovery needs both stdio pipes")
    request = {"method": method, "params": params, "id": request_id}
    process.stdin.write((json.dumps(request) + "\n").encode())
    deadline = time.monotonic() + 35
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([process.stdout], [], [], remaining)[0]:
            raise TimeoutError(f"Codex did not answer {method}")
        line = process.stdout.readline()
        if not line:
            raise RuntimeError(f"Codex stopped while handling {method}")
        reply = json.loads(line)
        if reply.get("id") == request_id:
            if "error" in reply:
                raise RuntimeError(f"{method} failed: {reply['error']}")
            return reply["result"]


class CodexInstallTest(unittest.TestCase):
    def setUp(self) -> None:
        executable = os.environ.get("CODEX_BIN") or shutil.which("codex")
        if not executable or not Path(executable).is_absolute():
            self.fail("Set CODEX_BIN or put codex on PATH")
        self.codex = str(Path(executable).resolve())
        temp = tempfile.TemporaryDirectory(prefix="anvil codex ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.config = self.home / ".codex"
        self.cwd = self.home / "unrelated project"
        self.market = self.home / "Anvil for Codex"
        for directory in (self.config, self.cwd, self.home / "tmp"):
            directory.mkdir()
        self.env = {
            "HOME": str(self.home), "CODEX_HOME": str(self.config), "TMPDIR": str(self.home / "tmp"),
            "PATH": os.environ["PATH"], "TERM": "dumb", "PYTHONDONTWRITEBYTECODE": "1",
            "ANVIL_PYTHON": sys.executable, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_ALLOW_PROTOCOL": "",
        }

    def run_command(self, *args: str) -> str:
        result = subprocess.run(
            args, cwd=self.cwd, env=self.env, capture_output=True, text=True, timeout=45, stdin=subprocess.DEVNULL,
        )
        self.assertEqual(result.returncode, 0, f"{args!r}\n{result.stdout}\n{result.stderr}")
        return result.stdout

    def plugin(self, *args: str) -> dict:
        return json.loads(self.run_command(self.codex, "plugin", *args, "--json"))

    def unpack_marketplace(self) -> str:
        out = self.home / "dist"
        built = json.loads(self.run_command(sys.executable, str(ROOT / "scripts/build-dist.py"), "--out-dir", str(out)))
        version = built["version"]
        archive = out / f"anvil-codex-mcp-plugin-v{version}.zip"
        self.run_command("unzip", "-q", str(archive), "-d", str(self.market))
        return version

    def check_discovery(self, cache: Path, version: str) -> None:
        # No chat, model request or login. Query only the host's local inventory.
        with subprocess.Popen(
            [self.codex, "app-server", "--stdio"], env=self.env, cwd=self.cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
        ) as process:
            try:
                info = rpc(process, 1, "initialize", clientInfo={"name": "anvil-install", "version": "1"})
                self.assertEqual(Path(info["codexHome"]).resolve(), self.config)
                if process.stdin is None:
                    self.fail("Missing Codex input pipe")
                process.stdin.write(b'{"method":"initialized","params":{}}\n')
                skills = rpc(process, 2, "skills/list", forceReload=True)["data"][0]
                servers = rpc(process, 3, "mcpServerStatus/list")["data"]
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
        expected = {f"anvil:{f.parent.name}" for f in (ROOT / "skills").glob("*/SKILL.md")}
        self.assertEqual(len(expected), 11)
        loaded = [s for s in skills["skills"] if s.get("pluginId") == PLUGIN and s["enabled"]]
        self.assertCountEqual([s["name"] for s in loaded], expected)
        self.assertTrue(all(Path(s["path"]).resolve().is_relative_to(cache) for s in loaded))
        found = [s for s in servers if s.get("pluginId") == PLUGIN]
        self.assertEqual(len(found), 1, "Codex must start the packaged MCP server")
        self.assertEqual(found[0]["serverInfo"]["version"], version)
        self.assertEqual(set(found[0]["tools"]), TOOLS)

    def check_doctor(self, cache: Path) -> None:
        data = self.cwd / "doctor-state"
        report = json.loads(self.run_command(str(cache / "bin" / "anvil"), "doctor", "--data-dir", str(data)))
        self.assertEqual((report["status"], report.get("distribution")), ("pass", "codex-mcp-plugin"), report)
        self.assertEqual(Path(report["plugin_root"]).resolve(), cache)
        self.assertEqual(Path(report["data_dir"]).resolve(), data)
        self.assertTrue(report["invariants"]["pass"], report)
        self.assertTrue(report["minimal_path"]["pass"], report)
        self.assertTrue(report["mcp_handshake"]["pass"], report)
        self.assertEqual(report["mcp_handshake"]["tool_count"], len(TOOLS))
        hooks = report["hooks_contract"]
        self.assertTrue(hooks["pass"], report)
        self.assertIs(hooks.get("skipped"), True, hooks)
        self.assertEqual(hooks.get("cases", []), [], hooks)

    def test_local_plugin_install_and_uninstall(self) -> None:
        """REQ-025: Install directly from the shipped Codex archive."""
        print(self.run_command(self.codex, "--version").strip(), flush=True)
        version = self.unpack_marketplace()
        registration = self.plugin("marketplace", "add", str(self.market))
        self.assertEqual(registration["marketplaceName"], MARKET)
        self.assertEqual(Path(registration["installedRoot"]).resolve(), self.market)
        self.assertFalse(registration["alreadyAdded"])
        self.assertEqual(self.plugin("list", "--marketplace", MARKET)["installed"], [])
        install = self.plugin("add", PLUGIN)
        self.assertEqual((install["pluginId"], install["version"]), (PLUGIN, version))
        self.assertEqual(install["authPolicy"], "ON_INSTALL")
        cache = Path(install["installedPath"]).resolve()
        self.assertTrue(cache.is_relative_to(self.config / "plugins/cache"))
        entry, = self.plugin("list", "--marketplace", MARKET)["installed"]
        self.assertEqual(entry["pluginId"], PLUGIN)
        self.assertTrue(entry["enabled"])
        self.assertEqual(entry["installPolicy"], "AVAILABLE")
        self.check_discovery(cache, version)
        self.check_doctor(cache)
        self.plugin("remove", PLUGIN)
        self.assertFalse(cache.exists())
        self.assertEqual(self.plugin("list", "--marketplace", MARKET)["installed"], [])
        removed = self.plugin("marketplace", "remove", MARKET)
        self.assertEqual(removed["marketplaceName"], MARKET)
        self.assertIsNone(removed["installedRoot"])
        self.assertTrue(self.market.is_dir())


if __name__ == "__main__":
    unittest.main()
