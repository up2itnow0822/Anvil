"""POSIX installer lifecycle in an isolated HOME (REQ-001, REQ-005, REQ-030)."""
from __future__ import annotations

import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestInstallerE2E(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "home with spaces"
        self.home.mkdir()
        self.env = {"HOME": str(self.home), "PATH": "/usr/bin:/bin", "ANVIL_PYTHON": sys.executable, "TERM": "dumb"}
        self.dest = self.home / ".gemini/config/plugins/anvil"
        self.data_dir = self.home / ".gemini/antigravity/plugin_data/anvil"
        self.cli = self.home / ".local/bin/anvil"

    def _install(self, *args: str, source: Path = REPO_ROOT) -> subprocess.CompletedProcess[str]:
        cmd = ["/bin/sh", str(source / "scripts/install.sh"), *args]
        with subprocess.Popen(
            cmd, cwd=source, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, start_new_session=True,
        ) as proc:
            try:
                stdout, stderr = proc.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                self.fail(f"Installer timed out: {args}")
        return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)

    def _copy_source(self, name: str) -> Path:
        return shutil.copytree(
            REPO_ROOT, self.root / name,
            ignore=shutil.ignore_patterns(".git", "__pycache__", "dist", "evidence", "node_modules"),
        )

    def test_install_check_upgrade_doctor_uninstall_cycle(self) -> None:
        self.assertEqual(self._install("--check").returncode, 2)

        installed = self._install("--install", "--doctor")
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        self.assertIn("Anvil doctor PASS", installed.stdout)
        self.assertTrue((self.dest / ".antigravity-plugin/plugin.json").is_file())
        self.assertEqual(self.cli.readlink(), self.dest / "bin/anvil")
        version = subprocess.run(
            [str(self.cli), "--version"], env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn("anvil ", version.stdout)
        self.assertEqual(self._install("--check").returncode, 0)

        marker = self.data_dir / "user-marker.txt"
        marker.write_text("keep-me", encoding="utf-8")
        upgraded = self._install("--upgrade", "--doctor")
        self.assertEqual(upgraded.returncode, 0, upgraded.stdout + upgraded.stderr)
        self.assertIn("Anvil doctor PASS", upgraded.stdout)
        self.assertNotIn("Run ", upgraded.stderr)
        self.assertEqual(marker.read_text(encoding="utf-8"), "keep-me")
        self.assertEqual(self.cli.readlink(), self.dest / "bin/anvil")

        doctor = self._install("--doctor")
        self.assertEqual(doctor.returncode, 0, doctor.stdout + doctor.stderr)
        self.assertIn("Anvil doctor PASS", doctor.stdout)

        self.assertEqual(self._install("--uninstall").returncode, 0)
        self.assertFalse(self.dest.exists())
        self.assertFalse(self.cli.is_symlink())
        self.assertTrue(marker.is_file())
        self.assertEqual(self._install("--uninstall", "--purge-data").returncode, 0)
        self.assertFalse(self.data_dir.exists())

    def test_install_and_upgrade_exclude_only_rooted_generated_outputs(self) -> None:
        source = self._copy_source("source with generated outputs")
        build = subprocess.run(
            [sys.executable, "-B", str(source / "scripts/build-dist.py")], cwd=source, env=self.env,
            capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(build.returncode, 0, build.stdout + build.stderr)
        self.assertEqual(len(json.loads(build.stdout)["artifacts"]), 5)
        for relative in ("tests/analyzers/node_modules/dependency/index.js", "assets/dist/keep.txt",
                         "assets/node_modules/keep.txt"):
            path = source / relative
            path.parent.mkdir(parents=True)
            path.write_bytes(relative.encode())
        dependency = source / "tests/analyzers/node_modules/dependency/index.js"
        generated = {path: path.read_bytes() for path in [*(source / "dist").iterdir(), dependency]}
        copied = ("assets/dist/keep.txt", "assets/node_modules/keep.txt", "tests/analyzers/package-lock.json")
        omitted = ("dist", "tests/analyzers/node_modules")

        marker = self.data_dir / "prior-state.txt"
        for action in ("--install", "--upgrade"):
            with self.subTest(action=action):
                result = self._install(action, "--doctor", source=source)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Anvil doctor PASS", result.stdout)
                self.assertEqual([path for path in omitted if (self.dest / path).exists()], [])
                for path in copied:
                    self.assertEqual((self.dest / path).read_bytes(), (source / path).read_bytes(), path)
                self.assertEqual({path: path.read_bytes() for path in generated}, generated)
            if action == "--install":
                marker.write_bytes(b"retained installer state")
        self.assertEqual(marker.read_bytes(), b"retained installer state")

    def test_workspace_install_in_its_own_source_excludes_installed_copies(self) -> None:
        source = self._copy_source("workspace source")
        plugins = source / ".agents/plugins"
        installed = plugins / "anvil"
        first = self._install("--install", "--target", "workspace", source=source)
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        self.assertTrue((installed / "server/cli.py").is_file())
        self.assertFalse((installed / ".agents/plugins").exists())
        previous = installed / "previous-install-only.txt"
        previous.write_text("prior bundle", encoding="utf-8")

        upgrade = self._install("--upgrade", "--target", "workspace", source=source)
        self.assertEqual(upgrade.returncode, 0, upgrade.stdout + upgrade.stderr)
        self.assertTrue((installed / "server/cli.py").is_file())
        self.assertFalse((installed / ".agents/plugins").exists())
        self.assertFalse(previous.exists())
        self.assertEqual(list(plugins.iterdir()), [installed])

    def test_failed_upgrade_keeps_installed_files_metadata_and_cli_link(self) -> None:
        install = self._install("--install", "--doctor")
        self.assertEqual(install.returncode, 0, install.stdout + install.stderr)
        rule = self.dest / "rules/AGENTS.md"
        metadata = self.data_dir / ".install-meta.json"
        pinned_python = self.data_dir / "python_path"
        before = [path.read_bytes() for path in (rule, metadata, pinned_python)]
        incomplete = self._copy_source("incomplete source")
        (incomplete / "rules/AGENTS.md").unlink()

        upgrade = self._install("--upgrade", "--doctor", source=incomplete)
        self.assertEqual(upgrade.returncode, 1, upgrade.stdout + upgrade.stderr)
        self.assertIn("Missing rules/AGENTS.md", upgrade.stdout)
        self.assertEqual([path.read_bytes() for path in (rule, metadata, pinned_python)], before)
        self.assertEqual(self.cli.readlink(), self.dest / "bin/anvil")
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_empty_staged_doctor_cannot_replace_a_working_installation(self) -> None:
        self.assertEqual(self._install("--install").returncode, 0)
        original = (self.dest / "server/cli.py").read_bytes()
        source = self._copy_source("interrupted source")
        (source / "server/cli.py").write_bytes(b"")
        failed = self._install("--upgrade", "--doctor", source=source)
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertEqual(json.loads(failed.stdout)["status"], "fail")
        self.assertEqual((self.dest / "server/cli.py").read_bytes(), original)
        self.assertEqual(self._install("--doctor-only").returncode, 0)

    def test_cli_install_upgrade_and_uninstall_preserve_unrelated_entries(self) -> None:
        self.cli.parent.mkdir(parents=True)
        other = self.root / "other/anvil/bin/anvil"
        other.parent.mkdir(parents=True)
        other.write_text("other CLI", encoding="utf-8")
        other_dir = self.root / "other-directory"
        other_dir.mkdir()
        cases = {
            "file": None, "directory": None, "file symlink": other,
            "directory symlink": other_dir, "broken symlink": other.with_name("missing"),
        }
        for kind, target in cases.items():
            with self.subTest(kind=kind):
                if target is not None:
                    self.cli.symlink_to(target)
                elif kind == "directory":
                    self.cli.mkdir()
                else:
                    self.cli.write_text("existing CLI", encoding="utf-8")

                for action in ("--install", "--upgrade", "--uninstall"):
                    result = self._install(action)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    if action != "--uninstall":
                        self.assertIn(f"kept {self.cli} unchanged", result.stderr)
                    if target is not None:
                        self.assertEqual(self.cli.readlink(), target)
                        self.assertEqual(list(other_dir.iterdir()), [])
                    elif kind == "directory":
                        self.assertEqual(list(self.cli.iterdir()), [])
                    else:
                        self.assertFalse(self.cli.is_symlink())
                        self.assertEqual(self.cli.read_text(encoding="utf-8"), "existing CLI")

                if kind == "directory":
                    self.cli.rmdir()
                else:
                    self.cli.unlink()

    def test_codex_migrates_legacy_copies_but_preserves_edits(self) -> None:
        bundle = self.home / ".agents/plugins/anvil/skills"
        skills = self.home / ".agents/skills"
        result = self._install("--install", "--target", "codex")
        self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("anvil-ship", "anvil-review"):
            (skills / name).unlink()
            shutil.copytree(bundle / name, skills / name)
        local = skills / "anvil-review/SKILL.md"
        local.write_text("user-edited", encoding="utf-8")
        source = self._copy_source("next")
        (source / "skills/anvil-ship/SKILL.md").write_text("new release", encoding="utf-8")
        result = self._install("--upgrade", "--target", "codex", source=source)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((skills / "anvil-ship/SKILL.md").read_text(encoding="utf-8"), "new release")
        self.assertEqual(self._install("--uninstall", "--target", "codex").returncode, 0)
        self.assertEqual(list(skills.iterdir()), [local.parent])
        self.assertEqual(local.read_text(encoding="utf-8"), "user-edited")

    def test_codex_bridge_removes_only_managed_skills(self) -> None:
        skills = self.home / ".agents/skills"
        local = skills / "anvil-review/SKILL.md"
        local.parent.mkdir(parents=True)
        local.write_text("personal copy", encoding="utf-8")
        linked = skills / "anvil-ship"
        for action in ("--install", "--upgrade", "--uninstall"):
            result = self._install(action, "--target", "codex")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(local.read_text(encoding="utf-8"), "personal copy")
            if action == "--uninstall":
                self.assertEqual(list(skills.iterdir()), [local.parent])
            else:
                self.assertIn("kept", result.stderr)
                self.assertTrue(linked.is_symlink())
                self.assertTrue((linked / "SKILL.md").is_file())

    def test_upgrade_preserves_closed_wal_without_creating_sidecars(self) -> None:
        installed = self._install("--install")
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        seed = self.root / "seed state"
        saved = subprocess.run(
            [str(self.cli), "--data-dir", str(seed), "state", "handoff_save", "--content", "Retain this handoff"],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(saved.returncode, 0, saved.stdout + saved.stderr)
        source = seed / "state.sqlite"
        with closing(sqlite3.connect(str(source))) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            self.assertEqual(db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0], 0)
        # Some SQLite builds keep empty sidecars after closing the last connection.
        state = self.data_dir / "state.sqlite"
        shutil.copyfile(source, state)
        before = state.read_bytes()
        self.assertEqual(list(self.data_dir.glob("state.sqlite*")), [state])
        upgrade = self._install("--upgrade", "--doctor")
        self.assertEqual(upgrade.returncode, 0, upgrade.stdout + upgrade.stderr)
        self.assertIn("Anvil doctor PASS", upgrade.stdout)
        self.assertEqual(list(self.data_dir.glob("state.sqlite*")), [state])
        self.assertEqual(state.read_bytes(), before)

    def test_damaged_state_blocks_upgrade(self) -> None:
        installed = self._install("--install")
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        feedback = subprocess.run(
            [str(self.cli), "state", "feedback_add", "--title", "Retained feedback"],
            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=5,
        )
        self.assertEqual(feedback.returncode, 0, feedback.stdout + feedback.stderr)
        state = self.data_dir / "state.sqlite"
        valid = state.read_bytes()
        healthy = self._install("--upgrade", "--doctor")
        self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
        self.assertEqual(state.read_bytes(), valid)

        damaged = b"damaged Anvil database\n"
        state.write_bytes(damaged)
        metadata = self.data_dir / ".install-meta.json"
        previous_metadata = metadata.read_bytes()
        previous_file = self.dest / "previous-install-only.txt"
        previous_file.write_text("prior bundle", encoding="utf-8")
        failed = self._install("--upgrade", "--doctor")
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertIn("retained SQLite state", failed.stderr)
        self.assertEqual(state.read_bytes(), damaged)
        self.assertEqual(metadata.read_bytes(), previous_metadata)
        self.assertTrue(previous_file.is_file())

    def test_view_cannot_substitute_for_required_state_table(self) -> None:
        self.assertEqual(self._install("--install").returncode, 0)
        state = self.data_dir / "state.sqlite"
        with closing(sqlite3.connect(str(state))) as db:
            db.executescript("""
                CREATE VIEW receipts AS SELECT 1;
                CREATE TABLE handoffs(id INTEGER);
                CREATE TABLE solutions(id INTEGER);
                CREATE TABLE feedback_queue(id INTEGER);
            """)
        before = state.read_bytes()
        failed = self._install("--upgrade", "--doctor")
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        self.assertIn("Missing tables: receipts", failed.stderr)
        self.assertEqual(state.read_bytes(), before)

    def test_installer_doctor_never_substitutes_checkout_for_missing_target(self) -> None:
        dest = self.home / ".claude/plugins/local/anvil"
        for option in ("--doctor-only", "--doctor"):
            with self.subTest(option=option):
                missing = self._install(option, "--target", "claude")
                self.assertEqual(missing.returncode, 1, missing.stdout + missing.stderr)
                report = json.loads(missing.stdout)
                self.assertEqual((report["status"], report["host"]), ("fail", "claude"))
                self.assertEqual(Path(report["plugin_root"]), dest)
                self.assertIn("not installed", report["error"])
                self.assertFalse(dest.exists())
                self.assertFalse((self.home / ".claude/plugin_data/anvil").exists())

    def test_installer_doctor_checks_target_even_when_its_cli_is_damaged(self) -> None:
        dest = self.home / ".claude/plugins/local/anvil"
        args = ("--doctor-only", "--target", "claude")
        self.assertEqual(self._install("--install", "--target", "claude").returncode, 0)
        healthy = self._install(*args)
        self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
        result = json.loads(healthy.stdout)
        self.assertEqual(result["status"], "pass")
        self.assertEqual(Path(result["plugin_root"]).resolve(), dest.resolve())
        launcher = dest / "scripts/run-cli.sh"
        for fault in ("non-executable", "failed", "empty", "missing"):
            with self.subTest(fault=fault):
                if fault == "missing":
                    launcher.unlink()
                elif fault == "non-executable":
                    launcher.chmod(0o644)
                else:
                    launcher.write_text("#!/bin/sh\nexit " + ("9" if fault == "failed" else "0") + "\n", encoding="utf-8")
                    launcher.chmod(0o755)
                damaged = self._install(*args)
                self.assertEqual(damaged.returncode, 1, damaged.stdout + damaged.stderr)
                report = json.loads(damaged.stdout)
                self.assertEqual((report["status"], report["host"]), ("fail", "claude"))
                self.assertEqual(Path(report["plugin_root"]), dest)
                self.assertIn("scripts/run-cli.sh", report["error"])

    def test_installer_verifies_host_and_required_checks_in_success_reports(self) -> None:
        self.assertEqual(self._install("--install").returncode, 0)
        healthy = self._install("--doctor-only")
        self.assertEqual(healthy.returncode, 0, healthy.stdout + healthy.stderr)
        report = json.loads(healthy.stdout)
        for change in ({"host": "claude"}, {"distribution": "claude-plugin"}, {"invariants": None},
                       {"mcp_handshake": {"pass": True, "skipped": True}}, {"data_dir": str(self.root)}):
            with self.subTest(change=change):
                result = subprocess.run(
                    [sys.executable, "-I", "-B", str(REPO_ROOT / "scripts/verify_doctor.py"),
                     "antigravity", str(self.dest), str(self.data_dir), "0"],
                    input=json.dumps({**report, **change}), text=True, capture_output=True, timeout=5,
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertEqual(json.loads(result.stdout)["status"], "fail")

    def test_doctor_rejects_a_broken_installed_launcher(self) -> None:
        self.assertEqual(self._install("--install").returncode, 0)
        launcher = self.dest / "scripts/run-mcp.sh"
        launcher.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        doctor = self._install("--doctor")
        self.assertNotEqual(doctor.returncode, 0)
        report = json.loads(doctor.stdout)
        self.assertEqual(report["status"], "fail")
        self.assertFalse(report["mcp_handshake"]["pass"])
        self.assertTrue(report["hooks_contract"]["pass"])


if __name__ == "__main__":
    unittest.main()
