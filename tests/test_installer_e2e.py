"""Zero-mock end-to-end installer lifecycle & Windows JSON rewrite test in an isolated temp HOME (REQ-001, REQ-005)."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestInstallerE2E(unittest.TestCase):
    def test_install_check_upgrade_doctor_uninstall_cycle(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            iso_home = Path(td) / "home"
            iso_home.mkdir()
            env = {"HOME": str(iso_home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"), "TERM": "dumb"}
            inst = str(REPO_ROOT / "scripts" / "install.sh")

            self.assertEqual(subprocess.run(["/bin/sh", inst, "--check"], env=env, capture_output=True, text=True, check=False).returncode, 2)

            r1 = subprocess.run(["/bin/sh", inst, "--install", "--doctor"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r1.returncode, 0, f"Install failed:\n{r1.stdout}\n{r1.stderr}")
            self.assertIn("Anvil doctor PASS", r1.stdout)
            dest = iso_home / ".gemini" / "config" / "plugins" / "anvil"
            cli_link = iso_home / ".local" / "bin" / "anvil"
            self.assertTrue((dest / ".antigravity-plugin" / "plugin.json").is_file())
            self.assertTrue(cli_link.is_symlink())
            r_ver = subprocess.run([str(cli_link), "--version"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_ver.returncode, 0, f"Symlinked CLI failed: {r_ver.stderr}")
            self.assertIn("anvil ", r_ver.stdout)
            self.assertEqual(subprocess.run(["/bin/sh", inst, "--check"], env=env, capture_output=True, text=True, check=False).returncode, 0)

            # --upgrade --doctor MUST actually execute doctor and preserve persistent data
            data_dir = iso_home / ".gemini" / "antigravity" / "plugin_data" / "anvil"
            marker = data_dir / "user-marker.txt"
            marker.write_text("keep-me", encoding="utf-8")
            r3 = subprocess.run(["/bin/sh", inst, "--upgrade", "--doctor"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r3.returncode, 0, f"Upgrade failed:\n{r3.stdout}\n{r3.stderr}")
            self.assertIn("Anvil doctor PASS", r3.stdout)
            self.assertTrue(marker.is_file())
            self.assertTrue(cli_link.is_symlink())

            # Standalone --doctor also works cleanly
            r_doc = subprocess.run(["/bin/sh", inst, "--doctor"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_doc.returncode, 0)
            self.assertIn("Anvil doctor PASS", r_doc.stdout)

            # Uninstall removes plugin and ~/.local/bin/anvil symlink while preserving data unless --purge-data
            self.assertEqual(subprocess.run(["/bin/sh", inst, "--uninstall"], env=env, capture_output=True, text=True, check=False).returncode, 0)
            self.assertFalse(dest.exists())
            self.assertFalse(cli_link.exists())
            self.assertTrue(marker.is_file())
            self.assertEqual(subprocess.run(["/bin/sh", inst, "--uninstall", "--purge-data"], env=env, capture_output=True, text=True, check=False).returncode, 0)
            self.assertFalse(data_dir.exists())

    def test_windows_hooks_json_rewrite_produces_valid_json(self) -> None:
        raw = (REPO_ROOT / "hooks.json").read_text(encoding="utf-8")
        rewritten = raw.replace("./scripts/run-hook.sh", ".\\\\scripts\\\\run-hook.cmd")
        parsed = json.loads(rewritten)
        self.assertIn("anvil-hooks", parsed)
        cmd = parsed["anvil-hooks"]["SessionStart"][0]["command"]
        self.assertEqual(cmd, ".\\scripts\\run-hook.cmd session-start")


if __name__ == "__main__":
    unittest.main()
