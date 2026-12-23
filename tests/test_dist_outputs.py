"""Release publication on a real destination filesystem."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts._dist_outputs import _prepare, _RecoveryRequired, _replace_all, publish_outputs  # noqa: E402
from server import VERSION  # noqa: E402


class TestDistributionOutputs(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "old release"
        self.dest.mkdir()
        self.original = self.dest / f"anvil-claude-plugin-v{VERSION}.plugin"
        self.original.write_bytes(b"previous archive")
        self.note = self.dest / "notes.txt"
        self.note.write_bytes(b"unrelated")
        self.checksums = self.dest / "SHA256SUMS.txt"
        self.checksums.write_bytes(b"previous checksums")
        self.work = self.dest / ".anvil-publish"
        self.inputs = [self.root / name for name in (self.original.name, "added.zip", self.checksums.name)]
        for source in self.inputs:
            source.write_bytes(b"new " + source.name.encode())

    def _snapshot(self) -> dict[Path, tuple[bytes, int]]:
        return {p: (sha256(p.read_bytes()).digest(), p.stat().st_mtime_ns)
                for p in self.dest.rglob("*") if p.is_file()}

    def _build(self, checkout: Path, dest: Path) -> subprocess.CompletedProcess[str]:
        command = [sys.executable, "-B", str(checkout / "scripts/build-dist.py"), "--out-dir", str(dest)]
        return subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=60)

    def test_checkout_with_automatic_crlf_keeps_shell_launchers_usable(self) -> None:
        """REQ-031: Shell scripts need LF even in a Windows-style checkout."""
        source = self.root / "line endings"
        source.mkdir()
        launchers = [ROOT / "bin/anvil", *sorted((ROOT / "scripts").glob("*.sh"))]
        for path in [*launchers, ROOT / ".gitattributes"]:
            if path.is_file():
                local = source / path.relative_to(ROOT)
                local.parent.mkdir(exist_ok=True)
                shutil.copyfile(path, local)
        env = {"PATH": os.environ["PATH"], "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        if os.name == "nt":
            env["SystemRoot"] = os.environ["SystemRoot"]
        export = self.root / "export"
        for args in (("init", "-q", "--template="), ("add", "."), ("checkout-index", "-a", f"--prefix={export.as_posix()}/")):
            subprocess.run(["git", "-c", "core.autocrlf=true", *args], cwd=source, env=env,
                           capture_output=True, check=True, timeout=10)
        for path in launchers:
            exported = export / path.relative_to(ROOT)
            self.assertNotIn(b"\r", exported.read_bytes(), path)

    def _check_shell_entries(self, archive: Path) -> None:
        with zipfile.ZipFile(archive) as bundle:
            self.assertIn("bin/anvil", bundle.namelist())
            for entry in bundle.infolist():
                if entry.filename == "bin/anvil" or entry.filename.endswith(".sh"):
                    self.assertEqual((entry.external_attr >> 16) & 0o777, 0o755, entry.filename)
                    self.assertNotIn(b"\r\n", bundle.read(entry), entry.filename)

    def test_non_git_source_with_crlf_is_rejected_before_replacing_outputs(self) -> None:
        source = self._source_copy()
        script = source / "bin/anvil"
        script.write_bytes(script.read_bytes().replace(b"\n", b"\r\n"))
        before = self._snapshot()
        failed = self._build(source, self.dest)
        self.assertEqual(failed.returncode, 1, failed)
        self.assertIn("bin/anvil requires LF", json.loads(failed.stdout)["error"])
        self.assertEqual(self._snapshot(), before)

    def _source_copy(self) -> Path:
        return shutil.copytree(
            ROOT, self.root / "source tree",
            ignore=shutil.ignore_patterns(".git", "__pycache__", "dist", "node_modules", "uat"),
        )

    def test_rejects_silent_native_launchers_before_publication(self) -> None:
        """REQ-031: A successful process with no doctor or transport output is unusable."""
        source = self._source_copy()
        if os.name == "nt":
            noop = b"@exit /b 0\r\n"
            launchers = ("scripts/run-cli.cmd", "scripts/run-python.cmd", "scripts/run-mcp.cmd", "scripts/run-hook.cmd")
        else:
            noop = b"#!/bin/sh\n"
            launchers = ("bin/anvil", "scripts/run-cli.sh", "scripts/_find_python.sh", "scripts/run-mcp.sh",
                         "scripts/run-mcp-http.sh", "scripts/run-hook.sh")
        before = self._snapshot()
        absent = self.root / "absent"
        for relative in launchers:
            path = source / relative
            original = path.read_bytes()
            try:
                path.write_bytes(noop)
                for output in (self.dest, absent):
                    with self.subTest(launcher=relative, output=output.name):
                        failed = self._build(source, output)
                        self.assertEqual(failed.returncode, 1, failed)
                        result = json.loads(failed.stdout)
                        self.assertEqual(result["status"], "error")
                        self.assertIn(relative, result["error"].replace("\\", "/"))
                        self.assertEqual(self._snapshot(), before)
                        self.assertFalse(absent.exists())
            finally:
                path.write_bytes(original)
        restored = self._build(source, absent)
        self.assertEqual(restored.returncode, 0, restored)
        artifacts = json.loads(restored.stdout)["artifacts"]
        self.assertEqual(len(artifacts), 5)
        for artifact in artifacts:
            self._check_shell_entries(absent / artifact["name"])

    def test_obstructed_last_archive_preserves_all_outputs_then_recovers(self) -> None:
        """REQ-032: One unusable target cannot produce a mixed release."""
        blocked = self.dest / f"anvil-codex-mcp-plugin-v{VERSION}.zip"
        blocked.mkdir()
        marker = blocked / "unrelated"
        marker.write_bytes(b"keep")
        before = self._snapshot()
        failed = self._build(ROOT, self.dest)
        self.assertEqual(failed.returncode, 1, failed)
        result = json.loads(failed.stdout)
        self.assertEqual(result["status"], "error")
        self.assertIn(blocked.name, result["error"])
        self.assertEqual(self._snapshot(), before)
        self.assertFalse(self.work.exists())
        blocked.rename(self.root / "saved")
        retry = self._build(ROOT, self.dest)
        self.assertEqual(retry.returncode, 0, retry)
        self.assertEqual(json.loads(retry.stdout)["status"], "pass")
        self.assertEqual(len(list(self.dest.iterdir())), 8)
        self.assertEqual(self.note.read_bytes(), b"unrelated")
        self.assertNotEqual(self.original.read_bytes(), b"previous archive")
        self.assertNotEqual(self.checksums.read_bytes(), b"previous checksums")
        self.assertTrue(blocked.is_file())

    def test_failed_stage_preserves_prior_set_and_unrelated_entries(self) -> None:
        before = self._snapshot()
        self.inputs[-1].unlink()
        with self.assertRaises(FileNotFoundError):
            publish_outputs(self.inputs, self.dest)
        self.assertEqual(self._snapshot(), before)
        self.assertFalse(self.work.exists())

    def test_replacement_failure_restores_existing_and_removes_new_files(self) -> None:
        """REQ-032: Fail after two real renames, including one new destination."""
        before = self._snapshot()
        work = self.root / "stage"
        work.mkdir()
        outputs = _prepare(self.inputs, self.dest, work)
        outputs[-1].staged.unlink()
        with self.assertRaises(FileNotFoundError):
            _replace_all(outputs)
        self.assertFalse(outputs[0].staged.exists())
        self.assertFalse(outputs[1].staged.exists())
        self.assertEqual(self._snapshot(), before)

    def test_unfinished_publication_blocks_retry_and_keeps_recovery_files(self) -> None:
        self.work.mkdir()
        saved = self.work / "saved"
        saved.write_bytes(b"other build")
        before = self._snapshot()
        with self.assertRaisesRegex(ValueError, "busy or interrupted"):
            publish_outputs(self.inputs, self.dest)
        self.assertEqual(self._snapshot(), before)

    def test_reports_partial_recovery_and_continues_rolling_back(self) -> None:
        self.work.mkdir()
        (self.dest / "added.zip").write_bytes(b"prior second file")
        outputs = _prepare(self.inputs, self.dest, self.work)
        # A second failure during rollback must not prevent earlier restorations.
        saved = self.work / "previous" / "added.zip"
        saved.rename(self.root / "displaced backup")
        outputs[-1].staged.unlink()
        with self.assertRaises(_RecoveryRequired) as caught:
            _replace_all(outputs)
        self.assertIn(str(self.work), str(caught.exception))
        self.assertIn("added.zip", str(caught.exception))
        self.assertEqual(self.original.read_bytes(), b"previous archive")
        self.assertEqual((self.work / "previous" / self.checksums.name).read_bytes(), b"previous checksums")

    @unittest.skipIf(os.name == "nt", "POSIX file permissions and symbolic links")
    def test_links_are_not_followed_and_existing_modes_survive_retry(self) -> None:
        self.original.chmod(0o600)
        alias = self.dest / self.inputs[1].name
        for target in (self.note, self.root / "absent"):
            with self.subTest(target=target):
                alias.symlink_to(target)
                before = self._snapshot()
                with self.assertRaisesRegex(ValueError, "regular release file"):
                    publish_outputs(self.inputs, self.dest)
                self.assertTrue(alias.is_symlink())
                self.assertEqual(self._snapshot(), before)
                alias.unlink()
        publish_outputs(self.inputs, self.dest)
        self.assertEqual(stat.S_IMODE(self.original.stat().st_mode), 0o600)
        self.assertEqual(self.note.read_bytes(), b"unrelated")
        self.assertFalse((self.root / "absent").exists())
        for source in self.inputs:
            self.assertEqual((self.dest / source.name).read_bytes(), source.read_bytes())
