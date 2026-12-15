"""Portable checks for the real Windows installer templates. Native execution lives in windows_install.py."""
from __future__ import annotations

import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from server.engines.doctor_hosts import inspect_host  # noqa: E402

INSTALLER = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
TARGETS = ("antigravity", "claude", "cursor")


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _save(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value), encoding="utf-8")


def _render_hooks(path: Path, key: str, host: str, dest: Path, data: Path) -> None:
    document = _load(path)
    paths = (str(dest / "scripts/run-hook.cmd"), sys.executable, str(data))
    if host == "antigravity":
        prefix = 'call "{}" --installed-runtime "{}" "{}"'.format(*paths)
        suffix = ""
    else:
        prefix = "& '{}' --installed-runtime '{}' '{}'".format(*(p.replace("'", "''") for p in paths))
        suffix = "; exit $LASTEXITCODE"
    for name, entries in document[key].items():
        if name == "enabled":
            continue
        entry = entries[0].get("hooks", entries)[0]
        step = entry["command"].split()[1]
        entry["command"] = f"{prefix} {step} --platform {host}{suffix}"
        if host == "claude":
            entry["shell"] = "powershell"
    _save(path, document)


class WindowsLayoutTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory(prefix="anvil host ")
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / "Bill's profile"

    def _bundle(self, host: str, staged: bool) -> Path:
        # Render declarations from the repository's manifests and actual PowerShell target table.
        block = INSTALLER.split(f'  "{host}" {{', 1)[1].split("\n  }", 1)[0]
        fields = dict(re.findall(r'\$(\w+) = (?:Join-Path \$HomeDir )?"([^"]+)"', block))
        dest = self.home / fields["DestDir"].replace("\\", "/")
        data = self.home / fields["DataDir"].replace("\\", "/")
        root = dest.parent / (".anvil-install-" + "a" * 32) / "anvil" if staged else dest
        adapters = "agents" if host == "antigravity" else f"platform/{host}"
        shutil.copytree(ROOT / adapters, root / adapters)
        for name in ("Manifest", "McpFile", "HooksFile"):
            path = root / fields[name]
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / fields[name], path)
        self.manifest = root / fields["Manifest"]
        self.mcp = root / fields["McpFile"]
        self.server = fields["ServerName"]
        self.hooks = root / fields["HooksFile"]
        self.group = fields["HooksGroup"]
        document = _load(self.mcp)
        server = document["mcpServers"][self.server]
        runner = INSTALLER.split('$ModuleRunner = "', 1)[1].split('"', 1)[0]
        server["command"] = sys.executable
        server["args"] = ["-I", "-B", "-X", "utf8", "-u", "-c", runner, str(dest), "server.mcp_server", "--data-dir", str(data)]
        _save(self.mcp, document)
        _render_hooks(self.hooks, self.group, host, dest, data)
        return root

    def _check(self, root: Path, host: str, broken: Path | None = None) -> None:
        issues: list[str] = []
        self.assertEqual(inspect_host(root, self.home, issues, windows=True), host)
        if broken is None:
            self.assertEqual(issues, [])
        else:
            prefix = broken.relative_to(root).as_posix() + ":"
            self.assertTrue(any(i.startswith(prefix) for i in issues), issues)

    def test_staging_requires_final_paths_even_without_an_old_installation(self) -> None:
        for host in TARGETS:
            with self.subTest(host=host):
                root = self._bundle(host, staged=True)
                self._check(root, host)
                staged_mcp = self.mcp
                document = _load(staged_mcp)
                document["mcpServers"][self.server]["args"][7] = str(root)
                _save(staged_mcp, document)
                self._check(root, host, staged_mcp)
                self._check(self._bundle(host, staged=False), host)
                self._check(root, host, staged_mcp)

    def test_unrelated_copies_do_not_select_a_windows_host(self) -> None:
        self._check(ROOT, "")
        for host in TARGETS:
            dest = self._bundle(host, staged=False)
            self._check(dest.parent / ".anvil-install-not-a-guid" / "anvil", "")
            self._check(self.home / "checkout" / dest.relative_to(self.home), "")

    def test_mcp_requires_the_selected_interpreter_bootstrap_server_and_data(self) -> None:
        for host in TARGETS:
            root = self._bundle(host, staged=False)
            original = self.mcp.read_bytes()
            for field in ("command", 6, 7, 8, 10):
                with self.subTest(host=host, field=field):
                    document = json.loads(original)
                    server = document["mcpServers"][self.server]
                    if field == "command":
                        server["command"] = str(root / "other.exe")
                    else:
                        server["args"][field] += ".wrong"
                    _save(self.mcp, document)
                    self._check(root, host, self.mcp)
            self.mcp.write_bytes(original)
            self._check(root, host)

    def test_every_declared_hook_must_use_the_target_command(self) -> None:
        for host in TARGETS:
            root = self._bundle(host, staged=False)
            original = self.hooks.read_bytes()
            for name in _load(self.hooks)[self.group]:
                if name == "enabled":
                    continue
                with self.subTest(host=host, event=name):
                    document = json.loads(original)
                    entries = document[self.group][name]
                    handler = entries[0].get("hooks", entries)[0]
                    handler["command"] = handler["command"].replace("run-hook.cmd", "other.cmd")
                    _save(self.hooks, document)
                    self._check(root, host, self.hooks)
            self.hooks.write_bytes(original)
            self._check(root, host)

    def test_missing_or_malformed_declarations_keep_the_selected_target(self) -> None:
        for host in TARGETS:
            root = self._bundle(host, staged=False)
            for path in (self.manifest, self.hooks, self.mcp):
                with self.subTest(host=host, file=path.name):
                    original = path.read_bytes()
                    path.unlink()
                    self._check(root, host, path)
                    path.write_bytes(b"{")
                    self._check(root, host, path)
                    path.write_bytes(original)
            manifest = _load(self.manifest)
            manifest["version" if host == "antigravity" else "hooks"] = "wrong"
            _save(self.manifest, manifest)
            self._check(root, host, self.manifest)

    def test_claude_shell_and_cursor_mcp_reference(self) -> None:
        claude = self._bundle("claude", staged=False)
        hooks = _load(self.hooks)
        del hooks["hooks"]["SessionStart"][0]["hooks"][0]["shell"]
        _save(self.hooks, hooks)
        self._check(claude, "claude", self.hooks)
        cursor = self._bundle("cursor", staged=False)
        manifest = _load(self.manifest)
        manifest["mcpServers"] = "./.mcp.json"
        _save(self.manifest, manifest)
        self._check(cursor, "cursor", self.manifest)

    def test_required_agents_and_cursor_rule_must_be_present(self) -> None:
        for host in TARGETS:
            root = self._bundle(host, staged=False)
            agents = root / "agents" if host == "antigravity" else root / "platform" / host / "agents"
            files = list(agents.glob("anvil-*.md"))
            self.assertEqual(len(files), 3)
            if host == "cursor":
                files.append(root / "platform/cursor/rules/anvil-core.mdc")
            for path in files:
                with self.subTest(host=host, file=path.name):
                    original = path.read_bytes()
                    path.unlink()
                    self._check(root, host, path)
                    path.write_bytes(original)
            self._check(root, host)
