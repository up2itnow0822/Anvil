"""Real zero-mock tests for Streamable HTTP MCP bridge and Claude/ChatGPT upload bundles."""
from __future__ import annotations

import http.client
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from importlib.machinery import SourceFileLoader
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
from server import VERSION  # noqa: E402
from server.mcp_http import create_http_server  # noqa: E402

CODEX_CATALOG = ".agents/plugins/marketplace.json"
CLAUDE_COMMANDS = (
    'claude plugin marketplace add "$PWD" --scope user',
    "claude plugin install anvil@anvil-marketplace --scope user",
    "claude plugin uninstall anvil@anvil-marketplace --scope user",
    "claude plugin marketplace remove anvil-marketplace",
)
CODEX_COMMANDS = (
    'codex plugin marketplace add "$PWD"',
    "codex plugin add anvil@anvil-local",
    "codex plugin remove anvil@anvil-local",
    "codex plugin marketplace remove anvil-local",
)


def _load_build_module():
    spec = importlib.util.spec_from_file_location("build_dist", REPO_ROOT / "scripts" / "build-dist.py")
    if spec is None or not isinstance(spec.loader, SourceFileLoader):
        raise RuntimeError("Could not load scripts/build-dist.py as Python source")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _http_req(
    port: int,
    method: str,
    path: str,
    body: Optional[bytes] = None,
    headers: Optional[Dict[str, str]] = None,
) -> Tuple[int, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        hdrs = dict(headers or {})
        if body is not None:
            hdrs.setdefault("Content-Type", "application/json")
        conn.request(method, path, body=body, headers=hdrs)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


class TestStreamableHTTPMCP(unittest.TestCase):
    def test_http_mcp_auth_and_jsonrpc_lifecycle(self) -> None:
        token = "anvil-test-bearer-9921"
        with tempfile.TemporaryDirectory() as tmp:
            srv = create_http_server(host="127.0.0.1", port=0, data_dir=tmp, auth_token=token)
            port = srv.server_address[1]
            thread = threading.Thread(target=srv.serve_forever, daemon=True)
            thread.start()
            try:
                code, raw = _http_req(port, "GET", "/healthz")
                self.assertEqual(code, 200)
                health = json.loads(raw.decode("utf-8"))
                self.assertEqual(health["status"], "ok")
                self.assertEqual(health["transport"], "streamable-http")

                init_body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}).encode("utf-8")
                unauth_code, _ = _http_req(port, "POST", "/mcp", body=init_body)
                self.assertEqual(unauth_code, 401)
                bad_code, _ = _http_req(port, "POST", "/mcp", body=init_body, headers={"Authorization": "Bearer wrong"})
                self.assertEqual(bad_code, 401)

                auth_hdr = {"Authorization": f"Bearer {token}"}
                ok_code, ok_raw = _http_req(port, "POST", "/mcp", body=init_body, headers=auth_hdr)
                self.assertEqual(ok_code, 200)
                self.assertEqual(json.loads(ok_raw.decode("utf-8"))["result"]["serverInfo"]["version"], VERSION)

                notif_body = json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}).encode("utf-8")
                notif_code, _ = _http_req(port, "POST", "/mcp", body=notif_body, headers=auth_hdr)
                self.assertEqual(notif_code, 202)

                list_body = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}).encode("utf-8")
                list_code, list_raw = _http_req(port, "POST", "/mcp", body=list_body, headers=auth_hdr)
                self.assertEqual(list_code, 200)
                self.assertEqual(len(json.loads(list_raw.decode("utf-8"))["result"]["tools"]), 8)

                del_code, _ = _http_req(port, "DELETE", "/mcp", headers=auth_hdr)
                self.assertEqual(del_code, 204)
            finally:
                srv.shutdown()
                srv.server_close()
                thread.join(timeout=5)


class TestUploadReadyBundles(unittest.TestCase):
    def _assert_clean_archive(self, archive: Path) -> zipfile.ZipFile:
        zf = zipfile.ZipFile(archive, "r")
        names = zf.namelist()
        self.assertGreater(len(names), 10)
        self.assertEqual(len(names), len(set(names)), f"Duplicate entries in {archive.name}")
        for name in names:
            self.assertNotIn("__pycache__", name)
            self.assertNotIn(".DS_Store", name)
            self.assertFalse(name.startswith(".git/"))
            self.assertFalse(name.endswith(".pyc"))
        if "scripts/run-mcp.cmd" in names:
            self.assertIn("scripts/run-python.cmd", names)
            self.assertIn("scripts/run-cli.cmd", names)
        return zf

    def _verify_readme(self, zf: zipfile.ZipFile, *commands: str) -> str:
        readme = zf.read("README.md").decode("utf-8")
        self.assertIn(f"Version `{VERSION}`", readme)
        for required in ("## Prerequisites", "## Setup", "## Uninstall", "## Release evidence", "./bin/anvil doctor", *commands):
            self.assertIn(required, readme)
        self.assertNotIn("scripts/install.sh", readme)
        for label, target in re.findall(r"\[([^\]]+)\]\(([^)]+)\)", readme):
            if "://" not in target and not target.startswith("#"):
                self.assertIn(str(Path(target).as_posix()), zf.namelist(), (label, target))
        return readme

    def _verify_claude_plugin(self, plugin_path: Path) -> None:
        with self._assert_clean_archive(plugin_path) as zf:
            names = set(zf.namelist())
            self.assertIn(".claude-plugin/plugin.json", names)
            self.assertIn(".mcp.json", names)
            self.assertIn("hooks/hooks.json", names)
            self.assertNotIn(".antigravity-plugin/plugin.json", names)
            self.assertNotIn(CODEX_CATALOG, names)
            self.assertTrue((zf.getinfo("scripts/run-mcp.sh").external_attr >> 16) & 0o111)
            self._verify_readme(zf, "Claude Code", *CLAUDE_COMMANDS)
            for name in names:
                if name.endswith("/SKILL.md"):
                    frontmatter = zf.read(name).decode("utf-8").split("---", 2)[1].replace("description: >-", "description:")
                    self.assertNotIn("<", frontmatter)
                    self.assertNotIn(">", frontmatter)

    def _verify_claude_mcpb(self, mcpb_path: Path, tmp_root: Path) -> None:
        with self._assert_clean_archive(mcpb_path) as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            self.assertEqual(manifest["manifest_version"], "0.3")
            self.assertEqual(manifest["version"], VERSION)
            self.assertEqual(len(manifest["tools"]), 8)
            self.assertIn("icon.png", zf.namelist())
            self.assertNotIn(CODEX_CATALOG, zf.namelist())
            self._verify_readme(zf, "Claude Desktop", ".mcpb", "eight", "hooks")
            extract_dir = tmp_root / "mcpb_unpacked"
            zf.extractall(extract_dir)
            env = {"HOME": str(tmp_root), "PLUGIN_ROOT": str(extract_dir), "ANVIL_DATA_DIR": str(tmp_root / "mcpb_data")}
            req_blob = (
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
                + "\n"
                + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
                + "\n"
            )
            proc = subprocess.run(
                [sys.executable, "-B", "-u", "-m", "server.mcp_server"], input=req_blob, cwd=extract_dir,
                capture_output=True, text=True, env=env, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            lines = [json.loads(ln) for ln in proc.stdout.strip().splitlines()]
            self.assertEqual(len(lines[1]["result"]["tools"]), 8)

    def _run_bundled_cli(self, archive: zipfile.ZipFile) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            archive.extractall(tmp)
            # ZipFile.extractall does not restore Unix permissions.
            for name in ("bin/anvil", "scripts/run-cli.sh"):
                mode = archive.getinfo(name).external_attr >> 16
                self.assertTrue(mode & 0o111)
                (Path(tmp) / name).chmod(mode & 0o777)
            env = {"HOME": tmp, "PATH": os.environ["PATH"], "ANVIL_PYTHON": sys.executable}
            proc = subprocess.run(
                [str(Path(tmp) / "bin/anvil"), "--version"], cwd=tmp, env=env,
                capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertEqual(proc.stdout.strip(), f"anvil {VERSION}")

    def _verify_openai_archives(self, chatgpt_zip: Path, codex_zip: Path) -> None:
        with self._assert_clean_archive(chatgpt_zip) as zf:
            names = set(zf.namelist())
            self.assertIn("plugin.json", names)
            self.assertIn(".codex-plugin/plugin.json", names)
            self._run_bundled_cli(zf)
            self.assertNotIn("mcp.json", names)
            self.assertNotIn(".mcp.json", names)
            self.assertNotIn(CODEX_CATALOG, names)
            self._verify_readme(zf, "ChatGPT", "11", "local CLI", "MCP")
            root_m = json.loads(zf.read("plugin.json").decode("utf-8"))
            self.assertEqual(root_m["$schema"], "https://agent-plugins.org/schemas/1.0.0/plugin.schema.json")
            self.assertIn("com.openai", root_m["extensions"])
            self.assertEqual(len([n for n in names if n.startswith("skills/") and n.endswith("/SKILL.md")]), 11)
        with self._assert_clean_archive(codex_zip) as zf:
            names = set(zf.namelist())
            self.assertIn("plugin.json", names)
            self.assertIn(".codex-plugin/plugin.json", names)
            self._run_bundled_cli(zf)
            self.assertIn("mcp.json", names)
            self.assertIn("scripts/run-mcp.sh", names)
            self._verify_readme(zf, "Codex", *CODEX_COMMANDS)
            self.assertEqual(json.loads(zf.read(CODEX_CATALOG)), {"name": "anvil-local", "plugins": [{
                "name": "anvil", "source": {"source": "local", "path": "./"},
                "policy": {"installation": "AVAILABLE", "authentication": "ON_INSTALL"},
                "category": "Developer Tools",
            }]})
            mcp_cfg = json.loads(zf.read("mcp.json").decode("utf-8"))
            self.assertEqual(mcp_cfg["$schema"], "https://agent-plugins.org/schemas/1.0.0/mcp.schema.json")
            self.assertEqual(mcp_cfg["mcpServers"]["anvil"]["command"], "sh")
            self.assertEqual(mcp_cfg["mcpServers"]["anvil"]["type"], "stdio")

    def test_build_rejects_inconsistent_manifests_before_writing(self) -> None:
        mod = _load_build_module()
        fixtures = {
            ".cursor-plugin/plugin.json": None,
            ".claude-plugin/marketplace.json": b"{",
            ".claude-plugin/plugin.json": b'{"name":"anvil","version":"0.0.0"}',
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _copy_build_source(root / "checkout")
            output = root / "existing output"
            output.mkdir()
            marker = output / "SHA256SUMS.txt"
            marker.write_bytes(b"previous release checksums\n")
            for relative, replacement in fixtures.items():
                with self.subTest(manifest=relative):
                    path = source / relative
                    original = path.read_bytes()
                    if replacement is None:
                        path.unlink()
                    else:
                        path.write_bytes(replacement)
                    outcome = _run_in_checkout(source, "scripts/build-dist.py", "--out-dir", str(output))
                    result = json.loads(outcome.stdout)
                    self.assertNotEqual(outcome.returncode, 0, outcome.stdout)
                    self.assertEqual(result["status"], "error")
                    self.assertIn(relative, json.dumps(result), outcome.stderr)
                    self.assertEqual(list(output.iterdir()), [marker])
                    self.assertEqual(marker.read_bytes(), b"previous release checksums\n")
                    path.write_bytes(original)
            self.assertEqual(mod.build_all(source, output)["status"], "pass")

    def test_bumped_source_requires_matching_builder_and_packages_new_version(self) -> None:
        target = "37.8.4"
        mod = _load_build_module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _copy_build_source(root / "checkout")
            (source / "pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"\n', encoding="utf-8")
            output = root / "new release"
            bumped = _run_in_checkout(source, "-m", "server.cli", "ship", "version_sync", "--set-version", target)
            self.assertEqual(bumped.returncode, 0, bumped.stdout + bumped.stderr)
            self.assertEqual(json.loads(bumped.stdout)["versions"]["pyproject.toml"], target)
            rejected = mod.build_all(source, output)
            self.assertEqual(rejected["status"], "error", rejected)
            self.assertIn("loaded runtime version", rejected["error"])
            self.assertFalse(output.exists())

            built = _run_in_checkout(source, "scripts/build-dist.py", "--out-dir", str(output))
            self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
            report = json.loads(built.stdout)
            self.assertEqual(report["version"], target)
            self.assertEqual(len(report["artifacts"]), 5)
            self.assertTrue(all(f"-v{target}." in item["name"] for item in report["artifacts"]))
            for artifact, manifest in (
                ("claude-plugin", ".claude-plugin/plugin.json"),
                ("chatgpt-plugin", "plugin.json"),
                ("codex-mcp-plugin", ".codex-plugin/plugin.json"),
            ):
                with zipfile.ZipFile(output / f"anvil-{artifact}-v{target}.zip") as archive:
                    self.assertEqual(json.loads(archive.read(manifest))["version"], target)
                    if artifact == "claude-plugin":
                        marketplace = json.loads(archive.read(".claude-plugin/marketplace.json"))
                        self.assertEqual(marketplace["plugins"][0]["version"], target)

    def _build_checkout(self, source: Path, output: Path) -> Dict[str, Any]:
        built = _run_in_checkout(source, "scripts/build-dist.py", "--out-dir", str(output))
        self.assertEqual(built.returncode, 0, built.stdout + built.stderr)
        result = json.loads(built.stdout)
        self.assertEqual(result["status"], "pass")
        return result

    def test_release_bytes_are_independent_of_checkout_path(self) -> None:
        """REQ-031: Exclude generated paths inside the source and keep all outputs reproducible."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ordinary = _copy_build_source(root / "ordinary" / "checkout")
            nested = _copy_build_source(root / "dist" / "checkout")
            excluded = (
                "server/dist/generated.py", "server/__pycache__/junk.pyc", "server/engines/junk.pyo",
                "skills/anvil-plan/.DS_Store", "skills/anvil-plan/.git/generated.md",
                "skills/anvil-ue/.ruff_cache/generated.md", "server/.pytest_cache/generated.py",
            )
            for relative in excluded:
                path = nested / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"generated fixture\n")

            expected = root / "ordinary release"
            actual = root / "nested release"
            ordinary_report = self._build_checkout(ordinary, expected)
            nested_report = self._build_checkout(nested, actual)
            names = {item["name"] for item in ordinary_report["artifacts"]}
            self.assertEqual(len(names), 5)
            self.assertEqual({item["name"] for item in nested_report["artifacts"]}, names)
            for artifact in nested_report["artifacts"]:
                with zipfile.ZipFile(artifact["path"]) as archive:
                    self.assertIn("server/cli.py", archive.namelist())
                    if not artifact["name"].endswith(".mcpb"):
                        self.assertIn("skills/anvil-plan/SKILL.md", archive.namelist())
                    self.assertTrue(set(excluded).isdisjoint(archive.namelist()))
            outputs = names | {"UPLOAD-GUIDE.md", "SHA256SUMS.txt"}
            self.assertEqual({path.name for path in expected.iterdir()}, outputs)
            self.assertEqual({path.name for path in actual.iterdir()}, outputs)
            for name in sorted(outputs):
                with self.subTest(artifact=name):
                    self.assertEqual((actual / name).read_bytes(), (expected / name).read_bytes())

    def test_release_rejects_invalid_package_inputs_without_touching_destination(self) -> None:
        """REQ-031: An incomplete or invalid edition must prevent all delivery."""
        skills = ("build", "doctor", "maintain", "market", "plan", "relay", "research", "review", "ship", "uat", "ue")
        missing = (
            "assets/icon.png", "assets/logo.svg", "platform/claude/agents/anvil-scout.md",
            "server/__init__.py", "server/engines/__init__.py", "server/cli.py", "server/mcp_server.py",
            "server/mcp_http.py", "server/hook_engine.py", "server/state_db.py", "server/change_scope.py",
            "server/engines/market_pages.py", "server/tool_inputs.py", "scripts/run-cli.sh",
            "scripts/run-cli.cmd", "scripts/run-hook.cmd", "scripts/run-mcp.cmd", "scripts/run-python.cmd",
            *(f"skills/anvil-{skill}/SKILL.md" for skill in skills),
        )
        invalid = [(relative, None) for relative in missing] + [
            (".mcp.json", b"{"),
            ("server/engines/market_pages.py", b""),
            ("server/cli.py", b'"""CLI with its required entry point removed."""\n'),
            ("server/mcp_http.py", b"def unrelated():\n    return 0\n"),
            ("server/engines/edit_guard.py", b"def evaluate_file_mutation(*args):\n    return {}\n"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = _copy_build_source(root / "checkout")
            expected = root / "control release"
            existing = root / "existing release"
            absent = root / "absent parent" / "new release"
            self._build_checkout(source, expected)
            shutil.copytree(expected, existing)
            unrelated = existing / "unrelated.txt"
            unrelated.write_bytes(b"keep\n")
            snapshots = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in existing.iterdir()}
            for relative, replacement in invalid:
                path = source / relative
                saved = root / "saved input"
                path.rename(saved)
                try:
                    if replacement is not None:
                        path.write_bytes(replacement)
                    for output in (absent, existing):
                        with self.subTest(input=relative, output=output.name):
                            outcome = _run_in_checkout(source, "scripts/build-dist.py", "--out-dir", str(output))
                            self.assertNotEqual(outcome.returncode, 0, outcome.stdout)
                            result = json.loads(outcome.stdout)
                            self.assertEqual(result["status"], "error")
                            self.assertIn(relative, result["error"].replace("\\", "/"))
                            self.assertFalse(absent.parent.exists())
                            self.assertEqual(
                                {item.name: (item.read_bytes(), item.stat().st_mtime_ns) for item in existing.iterdir()},
                                snapshots,
                            )
                finally:
                    saved.replace(path)
            self._build_checkout(source, root / "restored release")
            for expected_path in expected.iterdir():
                self.assertEqual((root / "restored release" / expected_path.name).read_bytes(), expected_path.read_bytes())

    def test_build_and_validate_claude_and_chatgpt_archives(self) -> None:
        """REQ-025: Each archive ships usable local steps and only its own host configuration."""
        mod = _load_build_module()
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            out_dir = tmp_root / "dist"
            res: Dict[str, Any] = mod.build_all(REPO_ROOT, out_dir)
            self.assertEqual(res["status"], "pass")
            self.assertEqual(len(res["artifacts"]), 5)
            guide = (out_dir / "UPLOAD-GUIDE.md").read_text(encoding="utf-8")
            for command in (*CLAUDE_COMMANDS, *CODEX_COMMANDS, "unzip -q", "./bin/anvil doctor"):
                self.assertIn(command, guide)
            for artifact in res["artifacts"]:
                self.assertIn(artifact["name"], guide)
            self.assertTrue((out_dir / "SHA256SUMS.txt").is_file())

            claude_plugin = out_dir / f"anvil-claude-plugin-v{VERSION}.plugin"
            claude_zip = out_dir / f"anvil-claude-plugin-v{VERSION}.zip"
            self.assertEqual(claude_plugin.read_bytes(), claude_zip.read_bytes())

            self._verify_claude_plugin(claude_plugin)
            self._verify_claude_plugin(claude_zip)
            self._verify_claude_mcpb(out_dir / f"anvil-claude-desktop-v{VERSION}.mcpb", tmp_root)
            self._verify_openai_archives(
                out_dir / f"anvil-chatgpt-plugin-v{VERSION}.zip",
                out_dir / f"anvil-codex-mcp-plugin-v{VERSION}.zip",
            )


def _copy_build_source(target: Path) -> Path:
    return shutil.copytree(REPO_ROOT, target, ignore=shutil.ignore_patterns(".git", "__pycache__", "dist", "uat"))


def _run_in_checkout(source: Path, *args: str) -> subprocess.CompletedProcess[str]:
    home = source.parent / "home"
    home.mkdir(exist_ok=True)
    env = {
        "HOME": str(home),
        "PATH": os.environ.get("PATH", os.defpath),
        "ANVIL_DATA_DIR": str(source.parent / "plugin-data"),
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    return subprocess.run(
        [sys.executable, "-B", *args], cwd=source, env=env, capture_output=True, text=True, timeout=20,
    )


if __name__ == "__main__":
    unittest.main()
