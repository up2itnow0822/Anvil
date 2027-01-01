"""Run the public doctor from actual extracted distribution archives."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any

from server.engines.doctor_layout import FULL, check_layout


ROOT = Path(__file__).resolve().parents[1]
ARCHIVES = (
    ("claude-plugin", ".plugin"),
    ("claude-plugin", ".zip"),
    ("claude-desktop", ".mcpb"),
    ("chatgpt-plugin", ".zip"),
    ("codex-mcp-plugin", ".zip"),
)
CODEX_CATALOG = ".agents/plugins/marketplace.json"


class TestDoctorDistributions(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        temp = tempfile.TemporaryDirectory(prefix="anvil distribution ")
        cls.addClassCleanup(temp.cleanup)
        cls.workspace = Path(temp.name).resolve()
        cls.project = cls.workspace / "unrelated project"
        cls.project.mkdir()
        home = cls.workspace / "home"
        home.mkdir()
        cls.env = {
            "HOME": str(home), "PATH": "/usr/bin:/bin", "ANVIL_PYTHON": sys.executable,
            "ANVIL_SKIP_LIVE_GH": "1", "PYTHONDONTWRITEBYTECODE": "1",
            "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
        }
        artifacts = cls.workspace / "archives"
        proc = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/build-dist.py"), "--out-dir", str(artifacts)],
            cwd=cls.project, env=cls.env, capture_output=True, text=True, timeout=30, check=True,
        )
        version = json.loads(proc.stdout)["version"]
        cls.bundles: dict[tuple[str, str], Path] = {}
        for index, (profile, suffix) in enumerate(ARCHIVES, start=1):
            name = f"anvil-{profile}-v{version}{suffix}"
            destination = cls.workspace / "extracted" / f"bundle {index}"
            with zipfile.ZipFile(artifacts / name) as archive:
                archive.extractall(destination)
                for member in archive.infolist():
                    mode = (member.external_attr >> 16) & 0o777
                    if mode:
                        (destination / member.filename).chmod(mode)
            cls.bundles[profile, suffix] = destination

    def run_cli(self, bundle: Path, data: Path, *args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(bundle / "bin/anvil"), "--data-dir", str(data), *args],
            cwd=cwd or self.project, env=self.env, capture_output=True, text=True, timeout=30,
        )

    def doctor(self, bundle: Path, *args: str, data: Path | None = None) -> tuple[int, dict[str, Any]]:
        proc = self.run_cli(bundle, data or self.workspace / f"data-{bundle.name}", "doctor", *args)
        try:
            result = json.loads(proc.stdout)
        except json.JSONDecodeError:
            self.fail(f"Doctor did not return JSON (exit {proc.returncode}):\n{proc.stdout}\n{proc.stderr}")
        self.assertEqual(Path(result["plugin_root"]).resolve(), bundle)
        return proc.returncode, result

    def assert_skipped(self, check: dict[str, Any]) -> None:
        self.assertIs(check.get("skipped"), True, check)
        self.assertTrue(check.get("detail"), check)

    def assert_rejected(self, bundle: Path, diagnostic: str) -> dict[str, Any]:
        status, result = self.doctor(bundle)
        self.assertEqual((status, result["status"]), (1, "fail"), result)
        self.assertFalse(result["invariants"]["pass"], result)
        issues = "\n".join(result["invariants"]["issues"])
        self.assertIn(diagnostic.lower(), issues.lower(), result)
        return result

    def test_bundled_readmes_pass_their_own_market_audit(self) -> None:
        """REQ-025: Resolve links from the extracted folder using the shipped runtime."""
        for (profile, suffix), bundle in self.bundles.items():
            with self.subTest(archive=profile + suffix):
                proc = self.run_cli(bundle, self.workspace / "readme-data", "market", "audit", cwd=bundle)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                result = json.loads(proc.stdout)
                self.assertEqual(result["status"], "pass", result)
                self.assertEqual(result["docs_checked"], ["README.md"])
                self.assertEqual(result["findings"], [])

    def test_each_distribution_runs_its_applicable_probes(self) -> None:
        for (profile, suffix), bundle in self.bundles.items():
            with self.subTest(archive=profile + suffix):
                exit_code, result = self.doctor(bundle)
                self.assertEqual((exit_code, result["status"]), (0, "pass"), result)
                self.assertEqual(result["distribution"], profile)
                self.assertTrue(result["invariants"]["pass"], result)
                self.assertTrue(result["minimal_path"]["pass"], result)
                self.assert_skipped(result["agy_validate"])

                mcp = result["mcp_handshake"]
                if profile == "chatgpt-plugin":
                    self.assert_skipped(mcp)
                else:
                    self.assertFalse(mcp.get("skipped"), mcp)
                    self.assertTrue(mcp["pass"], mcp)
                    self.assertEqual(mcp["tool_count"], 8)

                hooks = result["hooks_contract"]
                if profile == "claude-plugin":
                    self.assertFalse(result["claude_validate"].get("skipped"), result["claude_validate"])
                    self.assertTrue(result["claude_validate"]["pass"], result["claude_validate"])
                    self.assertFalse(hooks.get("skipped"), hooks)
                    self.assertTrue(hooks["pass"], hooks)
                    events = [case["event"].replace("-", "").lower() for case in hooks["cases"]]
                    self.assertCountEqual(events, ["sessionstart", "pretooluse", "posttooluse", "stop"])
                else:
                    self.assert_skipped(result["claude_validate"])
                    self.assert_skipped(hooks)

    def test_damaged_archives_fail_with_actionable_paths(self) -> None:
        cases = (
            ("claude-plugin", ".plugin", "hooks/hooks.json", "hooks/hooks.json", None),
            ("claude-plugin", ".zip", ".mcp.json", ".mcp.json", b"{"),
            ("claude-desktop", ".mcpb", "manifest.json", "entry_point", None),
            ("chatgpt-plugin", ".zip", "skills/anvil-ship/SKILL.md", "anvil-ship", None),
            ("codex-mcp-plugin", ".zip", "mcp.json", "mcp.json", None),
            ("codex-mcp-plugin", ".zip", CODEX_CATALOG, f"Missing {CODEX_CATALOG}", None),
        )
        for index, (profile, suffix, relative, diagnostic, replacement) in enumerate(cases, start=1):
            with self.subTest(archive=profile + suffix, file=relative):
                bundle = self.workspace / f"damaged bundle {index}"
                shutil.copytree(self.bundles[profile, suffix], bundle)
                path = bundle / relative
                if profile == "claude-desktop":
                    manifest = json.loads(path.read_text(encoding="utf-8"))
                    manifest["server"]["entry_point"] = "server/cli.py"
                    path.write_text(json.dumps(manifest), encoding="utf-8")
                elif replacement is not None:
                    path.write_bytes(replacement)
                else:
                    path.unlink()
                result = self.assert_rejected(bundle, diagnostic)
                self.assertEqual(result["distribution"], profile)

    def test_codex_marketplace_catalog_integrity(self) -> None:
        """REQ-025: Check marketplace declarations in the standalone Codex bundle."""
        bundle = self.workspace / "codex catalog checks"
        shutil.copytree(self.bundles["codex-mcp-plugin", ".zip"], bundle)
        catalog = bundle / CODEX_CATALOG
        original = catalog.read_bytes()
        damaged = json.loads(original)
        damaged["plugins"][0]["source"]["path"] = "./missing/"
        for content in (b"{", json.dumps(damaged).encode("utf-8")):
            catalog.write_bytes(content)
            self.assert_rejected(bundle, f"Invalid {CODEX_CATALOG}")
        catalog.write_bytes(original)
        status, result = self.doctor(bundle)
        self.assertEqual(status, 0, result)

    def test_codex_cache_does_not_require_marketplace_catalog(self) -> None:
        """REQ-025: A host cache can contain just the plugin runtime."""
        bundle = Path(self.env["HOME"]) / ".codex/plugins/cache/anvil-local/anvil" / "1.2.3"
        shutil.copytree(self.bundles["codex-mcp-plugin", ".zip"], bundle)
        (bundle / CODEX_CATALOG).unlink()
        status, result = self.doctor(bundle)
        self.assertEqual((status, result["distribution"]), (0, "codex-mcp-plugin"), result)

    def test_codex_checks_declarations_and_launchers_independently(self) -> None:
        bundle = self.workspace / "codex launch checks"
        shutil.copytree(self.bundles["codex-mcp-plugin", ".zip"], bundle)
        launcher = bundle / "scripts/run-mcp.sh"
        # The host runs sh with a script argument and sources the interpreter helper.
        launcher.chmod(0o644)
        (bundle / "scripts/_find_python.sh").chmod(0o644)
        status, result = self.doctor(bundle)
        self.assertEqual(status, 0, result)
        manifest = bundle / "mcp.json"
        original = manifest.read_bytes()
        config = json.loads(original)
        config["mcpServers"]["anvil"]["args"] = ["./scripts/missing.sh"]
        manifest.write_text(json.dumps(config), encoding="utf-8")
        self.assert_rejected(bundle, "mcp.json")
        manifest.write_bytes(original)
        launcher.unlink()
        result = self.assert_rejected(bundle, "scripts/run-mcp.sh")
        self.assertFalse(result["mcp_handshake"]["pass"])
        self.assertFalse(result["mcp_handshake"].get("skipped"))

    def test_full_doctor_preserves_handoff_and_avoids_synthetic_writes(self) -> None:
        data = self.workspace / "retained state"
        note = "Continue reviewing the local release draft."
        saved = self.run_cli(ROOT, data, "state", "handoff_save", "--cwd", str(ROOT), "--content", note)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        self.assertTrue(json.loads(saved.stdout)["saved"])
        with closing(sqlite3.connect(str(data / "state.sqlite"))) as conn:
            before = list(conn.iterdump())

        status, result = self.doctor(ROOT, data=data)
        self.assertEqual((status, result["status"]), (0, "pass"), result)
        self.assertTrue(result["hooks_contract"]["pass"], result)
        self.assertTrue(result["sqlite_health"]["pass"], result)

        with closing(sqlite3.connect(str(data / "state.sqlite"))) as conn:
            self.assertEqual(conn.execute("SELECT content, consumed FROM handoffs").fetchall(), [(note, 0)])
            self.assertEqual(list(conn.iterdump()), before)

    def test_corrupt_retained_database_fails_without_replacement(self) -> None:
        data = self.workspace / "corrupt retained state"
        data.mkdir()
        database = data / "state.sqlite"
        damaged = b"Damaged SQLite file\n"
        database.write_bytes(damaged)
        bundle = self.bundles["claude-plugin", ".zip"]
        status, result = self.doctor(bundle, data=data)
        self.assertEqual((status, result["status"]), (1, "fail"), result)
        self.assertTrue(result["invariants"]["pass"], result)
        health = result["sqlite_health"]
        self.assertFalse(health["pass"], health)
        self.assertTrue(health.get("error") or health.get("detail"), health)
        self.assertEqual(database.read_bytes(), damaged)

    def test_closed_and_live_wal_state_are_read_without_losing_handoffs(self) -> None:
        bundle = self.bundles["chatgpt-plugin", ".zip"]
        live = self.workspace / "live state"
        saved = self.run_cli(bundle, live, "state", "handoff_save", "--content", "First")
        self.assertEqual(saved.returncode, 0, saved.stderr)
        closed = self.workspace / "closed state"
        closed.mkdir()
        with closing(sqlite3.connect(str(live / "state.sqlite"))) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone(), ("wal",))
            db.execute("PRAGMA wal_autocheckpoint=0")
            self.assertEqual(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
            shutil.copyfile(live / "state.sqlite", closed / "state.sqlite")
            # Keep the writer open so SQLite cannot clean up its WAL on exit.
            db.execute(
                "INSERT INTO handoffs(repo_root, conversation_id, content, consumed, created_at) "
                "SELECT repo_root, 'second', 'Second', 0, created_at FROM handoffs"
            )
            db.commit()
            self.assertGreater((live / "state.sqlite-wal").stat().st_size, 0)
            self.assertEqual((live / "state.sqlite").read_bytes(), (closed / "state.sqlite").read_bytes())
            status, result = self.doctor(bundle, data=live)
            self.assertEqual(status, 0, result)
            self.assertEqual(result["sqlite_health"]["rows"]["handoffs"], 2)
            self.assertEqual(db.execute("SELECT count(*) FROM handoffs WHERE consumed=0").fetchone()[0], 2)
        before = (closed / "state.sqlite").read_bytes()
        status, result = self.doctor(bundle, data=closed)
        self.assertEqual(status, 0, result)
        self.assertEqual(result["sqlite_health"]["rows"]["handoffs"], 1)
        self.assertEqual(list(closed.iterdir()), [closed / "state.sqlite"])
        self.assertEqual((closed / "state.sqlite").read_bytes(), before)

    def test_claude_hook_uses_its_own_package_from_another_python_project(self) -> None:
        bundle = self.bundles["claude-plugin", ".plugin"]
        project = self.workspace / "python project"
        (project / "server").mkdir(parents=True)
        (project / "server" / "__init__.py").write_text("", encoding="utf-8")
        payload = {"hook_event_name": "SessionStart", "cwd": str(project), "session_id": "test"}
        result = subprocess.run(
            [str(bundle / "scripts/run-hook.sh"), "session-start", "--platform", "claude"],
            input=json.dumps(payload), cwd=project, env=self.env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        response = json.loads(result.stdout)["hookSpecificOutput"]
        self.assertEqual(response["hookEventName"], "SessionStart")
        self.assertTrue(response["additionalContext"])

    def test_explicit_cwd_does_not_select_an_unrelated_manifest(self) -> None:
        other = self.workspace / "unrelated target"
        manifest = other / ".antigravity-plugin" / "plugin.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text('{"name":"unrelated","version":"1.0.0"}\n', encoding="utf-8")
        status, result = self.doctor(self.bundles["claude-plugin", ".zip"], "--cwd", str(other))
        self.assertEqual((status, result["status"]), (0, "pass"), result)
        self.assertEqual(result["distribution"], "claude-plugin")

    def test_codex_launchers_keep_packaged_runtime_inside_checkout(self) -> None:
        bundle = self.bundles["codex-mcp-plugin", ".zip"]
        data = self.workspace / "shadowed launcher state"
        cli = self.run_cli(bundle, data, "doctor", cwd=ROOT)
        req = [
            {"id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-06-18", "capabilities": {},
                "clientInfo": {"name": "distribution-doctor-test", "version": "1"},
            }},
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/call", "params": {"name": "anvil_doctor", "arguments": {}}},
        ]
        mcp = subprocess.run(
            [str(bundle / "scripts/run-mcp.sh"), "--data-dir", str(data)], cwd=ROOT, env=self.env,
            input="".join(json.dumps(dict(message, jsonrpc="2.0")) + "\n" for message in req),
            capture_output=True, text=True, timeout=30, check=True,
        )
        _, response = map(json.loads, mcp.stdout.splitlines())
        self.assertEqual(response["id"], 2)
        self.assertIs(response["result"]["isError"], False, response)
        self.assertEqual(cli.returncode, 0, cli.stdout + cli.stderr)
        results = {"cli": json.loads(cli.stdout), "mcp": response["result"]["structuredContent"]}
        for transport, result in results.items():
            with self.subTest(transport=transport):
                self.assertEqual(Path(result["plugin_root"]).resolve(), bundle)
                self.assertEqual(Path(result["data_dir"]).resolve(), data)
                self.assertEqual((result["status"], result["distribution"]), ("pass", "codex-mcp-plugin"))
                self.assert_skipped(result["hooks_contract"])
                self.assertTrue(result["mcp_handshake"]["pass"], result)
                self.assertEqual(result["mcp_handshake"]["tool_count"], 8)

    def test_full_layout_validates_antigravity_agent_tools(self) -> None:
        self.assertTrue(check_layout(ROOT, FULL)["pass"], check_layout(ROOT, FULL))
        with tempfile.TemporaryDirectory(prefix="anvil-agents-") as tmp:
            copy_root = Path(tmp) / "anvil"
            shutil.copytree(ROOT, copy_root, ignore=shutil.ignore_patterns(".git", "dist", "__pycache__"))
            critic = copy_root / "agents/anvil-code-critic.md"
            text = critic.read_text(encoding="utf-8")
            critic.write_text(text.replace("  - send_message", "  - call_mcp_tool\n  - send_message"), encoding="utf-8")
            bad = check_layout(copy_root, FULL)
            self.assertFalse(bad["pass"], bad)
            joined = "\n".join(bad["issues"])
            self.assertIn("anvil-code-critic.md", joined)
            self.assertIn("call_mcp_tool", joined)

            critic.write_text(text, encoding="utf-8")
            (copy_root / "agents/anvil-scout.md").unlink()
            missing = check_layout(copy_root, FULL)
            self.assertFalse(missing["pass"], missing)
            self.assertIn("Missing agents/anvil-scout.md", missing["issues"])
