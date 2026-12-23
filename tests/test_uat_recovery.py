"""Exercise interrupted UAT writes and committed evidence paths in real repositories."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path, PurePosixPath

from server.engines.uat_ledger import run_uat_tool

ROOT = Path(__file__).resolve().parents[1]


class TestUatRecovery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name)
        self.repo = base / "product"
        self.repo.mkdir()
        self.data = base / "state"
        self.env = dict(os.environ, PYTHONPATH=str(ROOT), PYTHONDONTWRITEBYTECODE="1",
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.ledger = self.repo / "uat/ledger.json"
        self.git("init", "-q")
        (self.repo / ".gitignore").write_text("uat/evidence/\n", encoding="utf-8")
        self.commit("Create acceptance fixture", ".gitignore")
        self.assertEqual(self.uat("init")["status"], "ok")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True,
                              capture_output=True, text=True, timeout=10).stdout.strip()

    def commit(self, message, *paths):
        self.git("add", "--", *paths)
        self.git("-c", "user.name=UAT", "-c", "user.email=uat@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", message)

    def uat(self, action, **options):
        return run_uat_tool(action, cwd=str(self.repo), data_dir=self.data, **options)

    def capture(self, marker):
        result = self.uat("capture_cli", command=[sys.executable, "-c", "import sys; print(sys.argv[1])", marker])
        self.assertEqual(result["stdout_preview"].strip(), marker)
        self.assertEqual(result["exit_code"], 0)
        return result["evidence_path"]

    def record(self, path, outcome="PASS"):
        result = self.uat("record_check", check_id="install", evidence_path=path, outcome=outcome)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["check"]["outcome"], outcome)

    @unittest.skipUnless(hasattr(signal, "SIGXFSZ"), "Requires POSIX file size limits and SIGXFSZ")
    def test_interrupted_ledger_save_recovers_without_working_tree_artifacts(self):
        evidence = self.capture("first pass")
        self.record(evidence)
        self.assertEqual(self.uat("finalize")["status"], "pass")
        self.commit("Save original acceptance", "uat")
        original = self.ledger.read_bytes()
        original_paths = set(self.ledger.parent.rglob("*"))
        wrapper = """
import resource
import signal
from server.cli import main
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_FSIZE, (2048, 2048))
signal.signal(signal.SIGXFSZ, signal.SIG_DFL)
raise SystemExit(main())
"""
        options = dict(check_id="retry", outcome="PASS", evidence_path=evidence, summary="x" * 16384)
        args = [part for key, value in options.items() for part in (f"--{key.replace('_', '-')}", value)]
        child = subprocess.run(
            [sys.executable, "-c", wrapper, "--data-dir", str(self.data), "uat", "record_check", *args],
            cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=15,
        )
        self.assertEqual(child.returncode, -signal.SIGXFSZ, child.stderr)
        self.assertEqual(self.ledger.read_bytes(), original)
        with self.subTest(stage="immediately after the crash"):
            self.assertEqual(set(self.ledger.parent.rglob("*")), original_paths)
        self.assertEqual(self.uat("record_check", **options)["status"], "ok")
        report = self.uat("revalidate")
        with self.subTest(stage="after retry"):
            self.assertEqual((report["status"], report["checks_passed"]), ("pass", 2), report)
            self.assertEqual(set(self.ledger.parent.rglob("*")), original_paths)
            self.commit("Save retried acceptance", "uat/ledger.json")
            self.assertEqual(self.git("status", "--porcelain", "--untracked-files=all"), "")
        self.ledger.with_name(".ledger.json.unrelated").write_text("Unrelated file", encoding="utf-8")
        self.assertEqual(self.uat("revalidate")["status"], "fail")

    def assert_committed_history_accepts_aliases(self, legacy):
        earlier = [self.capture(f"failed attempt {index}") for index in range(4)]
        aliases = [f"./{earlier[0]}", f"uat/./evidence/./{PurePosixPath(earlier[1]).name}",
                   rf".\uat\.\evidence\{PurePosixPath(earlier[2]).name}",
                   f"uat/evidence/../evidence/{PurePosixPath(earlier[3]).name}"]
        mixed = earlier[0].upper().replace("UAT/", "uat/")
        if (self.repo / mixed).is_file():
            aliases[0] = "./" + mixed
        for path, alias in zip(earlier, aliases):
            self.record(path if legacy else alias, "FAIL")
        saved = json.loads(self.ledger.read_bytes())["checks"]
        self.assertEqual([row["evidence_path"] for row in saved], earlier)
        latest = self.capture("passing attempt")
        self.record(latest)
        self.assertEqual(self.uat("finalize")["status"], "pass")
        if legacy:
            ledger = json.loads(self.ledger.read_bytes())
            for check, alias in zip(ledger["checks"], aliases):
                check["evidence_path"] = alias
            self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        self.git("add", "-f", *earlier, latest)
        self.commit("Keep the failed attempts with the passing result", "uat")
        original = self.ledger.read_bytes()
        report = self.uat("revalidate")
        self.assertEqual((report["status"], report["checks_passed"]), ("pass", 1), report)
        self.assertEqual(self.ledger.read_bytes(), original)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_recorded_relative_legacy_spellings_match_committed_retry_artifacts(self):
        self.assert_committed_history_accepts_aliases(legacy=False)

    def test_stored_relative_legacy_spellings_match_committed_retry_artifacts(self):
        self.assert_committed_history_accepts_aliases(legacy=True)

    def test_distinct_case_variant_does_not_exempt_an_unrecorded_file(self):
        path = "uat/evidence/result.txt"
        original = self.repo / path
        original.write_bytes(b"manual acceptance")
        extra = original.with_name("RESULT.txt")
        if extra.exists():
            self.skipTest("This filesystem resolves both names to the same entry.")
        self.git("add", "-f", path)
        self.commit("Track a manual capture", "uat")
        self.record(path)
        self.assertEqual(self.uat("revalidate")["status"], "pass")
        os.link(original, extra)
        self.git("add", "-f", str(extra.relative_to(self.repo)))
        self.commit("Include an unrelated same-content file", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
