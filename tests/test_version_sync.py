"""Verify release version synchronization through the shipping API and CLI."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from server.engines.market_audit import run_market_audit
from server.engines.ship_engine import run_ship_tool
from server.engines.version_sync import _apply

REPO_ROOT = Path(__file__).resolve().parent.parent
TARGET = "2.4.0-rc.1+build.5"


class TestVersionSync(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.root = Path(workspace.name)
        self.repo = self.root / "project"
        self.repo.mkdir()

    def write(self, rel: str, content: str) -> Path:
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content.encode("utf-8"))
        return path

    def ship(self, action: str = "version_sync", **options: Any) -> dict[str, Any]:
        return run_ship_tool(action, cwd=str(self.repo), data_dir=self.root / "data", **options)

    def assert_rejected(self, paths: tuple[Path, ...], target: str = TARGET) -> None:
        before = {path: path.read_bytes() for path in paths}
        try:
            result = self.ship(version=target)
        finally:
            self.assertEqual({path: path.read_bytes() for path in paths}, before)
        self.assertNotEqual(result["status"], "pass", result)

    def test_mixed_manifests_report_versions_and_repair_via_cli(self) -> None:
        self.write("plugin.json", '{"name": "demo", "version": "1.0.0"}\n')
        self.write("package.json", '{"name": "demo", "private": true, "version": "1.1.0"}\n')
        self.write(
            ".claude-plugin/marketplace.json",
            '{"name": "demo-market", "plugins": [{"name": "demo", "source": "./", "version": "1.2.0"}]}\n',
        )
        self.write("server/__init__.py", 'VERSION = "1.3.0"\n')
        source = '''[tool.release]
version = "9.9.9"
metadata = { version = "8.8.8" }
template = """
[project]
version = "7.7.7"
"""

[project]
name = "demo"
version = '1.4.0' # Distribution version

[tool.after]
version = "6.6.6"
'''
        toml = self.write("pyproject.toml", source)
        expected = {
            "plugin.json": "1.0.0",
            "package.json": "1.1.0",
            ".claude-plugin/marketplace.json": "1.2.0",
            "server/__init__.py": "1.3.0",
            "pyproject.toml": "1.4.0",
        }

        initial = self.ship()
        self.assertNotEqual(initial["status"], "pass")
        self.assertFalse(initial["in_sync"])
        self.assertEqual(initial["versions"], expected)

        home = self.root / "home"
        home.mkdir()
        result = subprocess.run(
            [sys.executable, "-m", "server.cli", "ship", "version_sync",
             "--cwd", str(self.repo), "--set-version", TARGET, "--data-dir", str(self.root / "data")],
            cwd=REPO_ROOT,
            env={"HOME": str(home), "PATH": os.defpath, "PYTHONDONTWRITEBYTECODE": "1"},
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        applied = json.loads(result.stdout)
        self.assertEqual(applied["status"], "pass", applied)
        self.assertIs(applied.get("in_sync"), True, applied)
        self.assertCountEqual(applied["updated"], expected)
        self.assertEqual(applied["versions"], dict.fromkeys(expected, TARGET))
        self.assertEqual(toml.read_bytes(), source.replace("'1.4.0'", f"'{TARGET}'").encode())
        self.assertIs(json.loads((self.repo / "package.json").read_text())["private"], True)

        before = {rel: (self.repo / rel).read_bytes() for rel in expected}
        unchanged = self.ship(version=TARGET)
        self.assertEqual(unchanged["status"], "pass", unchanged)
        self.assertIs(unchanged.get("in_sync"), True, unchanged)
        self.assertEqual(unchanged["versions"], applied["versions"])
        self.assertEqual(unchanged["updated"], [])
        self.assertEqual({rel: (self.repo / rel).read_bytes() for rel in expected}, before)

    def test_preserves_crlf_quotes_and_comments(self) -> None:
        for quote in ("'", '"'):
            with self.subTest(quote=quote):
                sources = {
                    "pyproject.toml": f"[project]\r\nversion = {quote}1.0.0{quote} # package\r\n",
                    "server/__init__.py": f"VERSION = {quote}1.0.0{quote}  # runtime\r\n",
                }
                paths = {rel: self.write(rel, text) for rel, text in sources.items()}
                applied = self.ship(version=TARGET)
                self.assertEqual(applied["status"], "pass", applied)
                self.assertIs(applied.get("in_sync"), True, applied)
                versions = dict.fromkeys(sources, TARGET)
                self.assertEqual(applied["versions"], versions)
                expected = {rel: text.replace("1.0.0", TARGET).encode() for rel, text in sources.items()}
                self.assertEqual({rel: path.read_bytes() for rel, path in paths.items()}, expected)

    def test_invalid_project_version_leaves_other_manifests_untouched(self) -> None:
        for label, project in {
            "malformed": '[project]\nversion = "1.0.0\n',
            "duplicate key": '[project]\nversion = "1.0.0"\nversion = "1.1.0"\n',
            "duplicate table": '[project]\nversion = "1.0.0"\n[project]\nname = "sample"\n',
            "non-string": '[project]\nversion = ["1.0.0"]\n',
            "dynamic": '[project]\ndynamic = ["version"]\n',
            "dynamic table": '[project]\nversion = "1.0.0"\n[project.dynamic]\nversion = true\n',
            "dynamic key": '[project]\nversion = "1.0.0"\ndynamic.version = true\n',
            "duplicate member": '[project]\nversion="1.0.0"\n[[tool.poetry.source]]\nname="x"\nname="y"\n',
        }.items():
            with self.subTest(case=label):
                plugin = self.write("plugin.json", '{"version": "1.0.0"}\n')
                self.assert_rejected((plugin, self.write("pyproject.toml", project)))

    def test_malformed_json_leaves_earlier_manifest_untouched(self) -> None:
        plugin = self.write("plugin.json", '{"version": "1.0.0"}\n')
        package = self.write("package.json", '{"version":\n')
        self.assert_rejected((plugin, package))

    def test_compatible_target_required_for_python_projects(self) -> None:
        package = self.write("package.json", '{"version":"1.0.0"}')
        project = self.write("pyproject.toml", '[project]\nversion="1.0.0"\n')
        self.assert_rejected((package, project), "2.0.0-canary.1")
        project.write_text("[tool.poetry]\npackage-mode = false\n")
        result = self.ship(version="2.0.0-canary.1")
        self.assertEqual(result["versions"], {"package.json": "2.0.0-canary.1"})

    def test_static_project_with_multiple_poetry_sources(self) -> None:
        source = ('[project]\nversion = "1.0.0"\ndynamic = ["description"]\n'
                  '[[tool.poetry.source]]\nname = "first"\n[tool.poetry.source.meta]\nversion="9.9.9"\n'
                  '[[tool.poetry.source]]\nname = "second"\n[tool.poetry.source.meta]\nversion="9.9.9"\n')
        project = self.write("pyproject.toml", source)
        self.assertEqual(self.ship(version=TARGET)["status"], "pass")
        self.assertEqual(project.read_text(), source.replace("1.0.0", TARGET))

    def test_runtime_binding_is_static_and_module_scoped(self) -> None:
        plugin = self.write("plugin.json", '{"version":"1.0.0"}')
        source = 'DESCRIPTION = "Example\u2028suite"\nVERSION: str = "1.0.0"\n'
        for bad in ("from .metadata import CURRENT as VERSION", "del VERSION", "return", "VERSION = get_version()"):
            with self.subTest(statement=bad):
                runtime = self.write("server/__init__.py", source + bad + "\n")
                self.assert_rejected((plugin, runtime))
        source += 'def legacy():\n    VERSION = "0.3.0"\n    return VERSION\n'
        runtime = self.write("server/__init__.py", source)
        self.assertEqual(self.ship(version=TARGET)["status"], "pass")
        self.assertEqual(runtime.read_text(), source.replace("1.0.0", TARGET))

    def test_codex_manifest_and_missing_plugin_version(self) -> None:
        project = self.write("pyproject.toml", '[project]\nversion="1.0.0"\n')
        codex = self.write(".codex-plugin/plugin.json", '{"name":"demo"}')
        self.assert_rejected((project, codex))
        codex.write_text('{"name":"demo","version":"1.1.0"}')
        self.assertFalse(self.ship()["in_sync"])
        self.assertEqual(self.ship(version=TARGET)["status"], "pass")
        self.assertEqual(json.loads(codex.read_text())["version"], TARGET)

    def test_market_keeps_known_versions_when_release_scan_fails(self) -> None:
        self.write("README.md", "Version 8.8.8\n```sh\nrun\n```\n")
        self.write("package.json", '{"version":"3.2.1"}')
        self.write("pyproject.toml", '[project]\ndynamic=["version"]\n')
        self.assertFalse(self.ship()["in_sync"])
        result = run_market_audit(cwd=str(self.repo), record_receipt=False)
        self.assertIn("version-claim-drift", {issue["rule"] for issue in result["findings"]})

    def test_explicit_invalid_target_leaves_manifest_untouched(self) -> None:
        for target in ("not-a-version", "", "1.2.3\n", "01.2.3", "1.2.3-01", "1.2.3+x..y", "1.2.3-β"):
            with self.subTest(target=target):
                self.assert_rejected((self.write("plugin.json", '{"version": "1.0.0"}\n'),), target)

    def test_preflight_semver_check_fails_on_malformed_data(self) -> None:
        for content, expected in (('{"version": "1.0.0"}\n', True), ('{"version":\n', False)):
            with self.subTest(expected=expected):
                self.write("package.json", content)
                preflight = self.ship("preflight")
                checks = {check["name"]: check["pass"] for check in preflight["checks"]}
                self.assertIs(checks["semver_sync"], expected, preflight)

    def test_external_symlink_and_its_target_are_unchanged(self) -> None:
        original = b'{"version": "1.0.0"}\n'
        outside = self.root / "outside.json"
        outside.write_bytes(original)
        link = self.repo / "package.json"
        link.symlink_to(outside)
        self.assertNotEqual(self.ship(version=TARGET)["status"], "pass")
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.readlink(), outside)
        self.assertEqual(outside.read_bytes(), original)

    def test_ambiguous_or_invalid_json_blocks_read_and_update(self) -> None:
        plugin = self.write("plugin.json", '{"version":"1.0.0"}')
        for text in ('[]', '{"version":null}', '{"version":"1.0.0","version":"2.0.0"}',
                     '{"version":"9.2"}', '{"version":"01.0.0"}', '{"version":"1.0.0","other":NaN}'):
            with self.subTest(text=text):
                package = self.write("package.json", text)
                self.assertFalse(self.ship()["in_sync"])
                self.assert_rejected((plugin, package))

    def test_marketplace_and_json_only_change_owned_version_tokens(self) -> None:
        plugin = self.write(".claude-plugin/plugin.json", '{"name":"demo","version":"1.0.0"}')
        source = ('{"name":"market","plugins":[{"name":"other","source":"./other","version":"1.0.0"},\r\n'
                  ' {"name":"demo","source":"./","version" : "1.1.0"}],"metadata":{"version":"9.9.9"}}')
        marketplace = self.write(".claude-plugin/marketplace.json", source)
        raw = '{"meta":{"version":"1.0.0"},"nested":[0,2],"version" : "1.1.0","n":1.234567890123456789}'
        package = self.write("package.json", raw)
        self.assertEqual(self.ship(version=TARGET)["status"], "pass")
        self.assertEqual(marketplace.read_bytes(), source.replace("1.1.0", TARGET).encode())
        self.assertEqual(package.read_bytes(), raw.replace("1.1.0", TARGET).encode())
        local = {"name": "demo", "version": "1.0.0", "source": "./"}
        for entries in ([local, local], [dict(local, source="./elsewhere")], [{"name":"demo", "version":"1.0.0"}]):
            with self.subTest(entries=entries):
                marketplace.write_text(json.dumps({"name": "market", "plugins": entries}))
                self.assert_rejected((marketplace, plugin, package), "3.0.0")

    def test_versionless_project_and_tool_config_are_not_setter_targets(self) -> None:
        package = self.write("package.json", '{"private":true}')
        tools = self.write("pyproject.toml", '[tool.example]\nversion = "3.2.1"\n')
        self.assertEqual(self.ship()["versions"], {})
        self.assert_rejected((package, tools))
        self.write("plugin.json", '{"version":"1.0.0"}')
        self.assertEqual(self.ship(version=TARGET)["updated"], ["plugin.json"])
        self.assertIn("3.2.1", tools.read_text())

    def test_legacy_poetry_and_quoted_project_keys(self) -> None:
        for header in ('[tool.poetry]', '["project"]'):
            with self.subTest(table=header):
                text = header + "\n'version' = '1.0.0' # release\n"
                path = self.write("pyproject.toml", text)
                self.assertEqual(self.ship(version=TARGET)["status"], "pass")
                self.assertEqual(path.read_text(), text.replace("1.0.0", TARGET))
        conflict = '[project]\nversion = "1.0.0"\n[tool.poetry]\nversion = "1.1.0"\n'
        self.assert_rejected((self.write("pyproject.toml", conflict),))

    def test_staging_failure_preserves_files_and_permissions(self) -> None:
        first = self.write("plugin.json", '{"version":"1.0.0"}')
        second = self.write("pyproject.toml", '[project]\nversion="1.0.0"\n')
        first.chmod(0o640)
        if sys.platform == "darwin":
            subprocess.run(["/usr/bin/xattr", "-w", "org.anvil.test", "retain", first], check=True)
        second.chmod(0o444)
        try:
            self.assert_rejected((first, second))
        finally:
            second.chmod(0o600)
        self.assertEqual(self.ship(version=TARGET)["status"], "pass")
        self.assertEqual(first.stat().st_mode & 0o777, 0o640)
        if sys.platform == "darwin":
            attr = subprocess.check_output(["/usr/bin/xattr", "-p", "org.anvil.test", first])
            self.assertEqual(attr.strip(), b"retain")
        self.assertEqual(list(self.repo.glob(".anvil-version-*")), [])

    def test_disk_change_during_apply_restores_first_file_and_keeps_other_edit(self) -> None:
        original = {"plugin.json": '{"version":"1.0.0"}', "package.json": '{"version":"1.0.0"}'}
        proposed = dict.fromkeys(original, '{"version":"1.1.0"}')
        plugin = self.write("plugin.json", original["plugin.json"])
        package = self.write("package.json", '{"version":"2.0.0"}')
        with self.assertRaisesRegex(ValueError, "package.json changed"):
            _apply(self.repo, original, proposed, dict.fromkeys(original, "1.1.0"))
        self.assertEqual(plugin.read_text(), original["plugin.json"])
        self.assertEqual(package.read_text(), '{"version":"2.0.0"}')
        self.assertEqual(list(self.repo.glob(".anvil-version-*")), [])

    def test_failed_post_write_validation_restores_both_manifests(self) -> None:
        original = {"plugin.json": '{"version":"1.0.0"}', "pyproject.toml": '[project]\nversion="1.0.0"'}
        paths = {name: self.write(name, text) for name, text in original.items()}
        proposed = {k: v.replace("1.0.0", "2.0.0") for k, v in original.items()}
        with self.assertRaisesRegex(ValueError, "verification failed"):
            _apply(self.repo, original, proposed, dict.fromkeys(original, "3.0.0"))
        self.assertEqual({name: path.read_text() for name, path in paths.items()}, original)


if __name__ == "__main__":
    unittest.main()
