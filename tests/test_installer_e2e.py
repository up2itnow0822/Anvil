"""POSIX installer lifecycle in an isolated HOME (REQ-001, REQ-005)."""
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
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
            ignore=shutil.ignore_patterns(".git", "__pycache__", "dist", "evidence"),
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
