"""REQ-021: preserve UAT history across retries, damaged ledgers and independent callers."""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

ROOT = Path(__file__).resolve().parents[1]
METADATA = ("--title", "Install acceptance", "--journeys", "setup", "restore")
WORKERS = 8
# Child processes rendezvous outside the product checkout before returning their distinct outputs.
CAPTURE_CHILD = """
import pathlib
import sys
import time

ready = pathlib.Path(sys.argv[1])
marker = sys.argv[2]
(ready / marker).touch()
deadline = time.monotonic() + 15
while len(list(ready.iterdir())) < int(sys.argv[3]):
    if time.monotonic() >= deadline:
        sys.exit("other capture commands did not reach the barrier")
    time.sleep(0.002)
print(marker)
"""


class TestUatHistory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.repo = self.base / "product"
        self.repo.mkdir()
        self.env = dict(os.environ, HOME=str(self.base), PYTHONPATH=str(ROOT),
                        PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_GLOBAL=os.devnull,
                        GIT_CONFIG_NOSYSTEM="1", GIT_CEILING_DIRECTORIES=str(self.base))
        self.git("init", "-q")
        (self.repo / "README.md").write_text("Acceptance fixture\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("-c", "user.email=uat@example.invalid", "-c", "user.name=UAT",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Create product")
        self.head = self.git("rev-parse", "HEAD").strip()
        self.ledger = self.repo / "uat" / "ledger.json"
        self.cli("init", *METADATA)

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, env=self.env, check=True,
                              capture_output=True, text=True, timeout=10).stdout

    def command(self, profile=0):
        return [sys.executable, "-m", "server.cli", "--data-dir", str(self.base / f"data-{profile}"), "uat"]

    def invoke(self, action, *args, profile=0):
        proc = subprocess.run(self.command(profile) + [action, *args], cwd=self.repo, env=self.env,
                              capture_output=True, text=True, timeout=30)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.returncode, json.loads(proc.stdout)

    def cli(self, action, *args, profile=0, expected=0):
        code, result = self.invoke(action, *args, profile=profile)
        self.assertEqual(code, expected, result)
        return result

    def stored(self):
        return json.loads(self.ledger.read_text(encoding="utf-8"))

    def capture(self, marker, profile=0):
        result = self.cli("capture_cli", "--cmd-args", sys.executable, "-c", "import sys; print(sys.argv[1])",
                          marker, profile=profile)
        self.assertEqual(result["stdout_preview"].strip(), marker)
        self.assertEqual(result["exit_code"], 0)
        return result["evidence_path"]

    def check(self, check_id, evidence, outcome="PASS"):
        return self.cli("record_check", "--check-id", check_id, "--outcome", outcome,
                        "--evidence-path", evidence)["check"]

    def test_initialized_session_preserves_checks_metadata_and_finalized_log(self):
        check = self.check("install", self.capture("installed"))
        self.assertEqual(self.cli("finalize")["status"], "pass")
        log = self.repo / "uat" / "UAT-LOG.md"
        expected = self.ledger.read_bytes(), log.read_bytes()
        for args in (METADATA, (), ("--title", "Install acceptance"), ("--journeys", "setup", "restore")):
            with self.subTest(args=args):
                self.cli("init", *args, profile=1)
                self.assertEqual((self.ledger.read_bytes(), log.read_bytes()), expected)
                self.assertEqual(self.stored()["checks"], [check])
                self.assertEqual(self.cli("revalidate", profile=1)["checks_passed"], 1)

    def test_conflicting_metadata_preserves_ledger(self):
        self.check("install", self.capture("installed"))
        original = self.ledger.read_bytes()
        for args in (("--title", "Different"), ("--journeys", "upgrade")):
            with self.subTest(args=args):
                result = self.cli("init", *args, expected=1)
                self.assertEqual(result["status"], "error")
                self.assertTrue(result["error"].strip())
                self.assertEqual(self.ledger.read_bytes(), original)

    def test_log_without_ledger_is_not_reinitialized(self):
        self.check("install", self.capture("installed"))
        self.cli("finalize")
        log = self.ledger.with_name("UAT-LOG.md")
        before = log.read_bytes()
        self.ledger.rename(self.base / "original.json")
        error = self.cli("init", expected=1)["error"]
        self.assertIn("UAT-LOG.md", error)
        self.assertFalse(self.ledger.exists())
        self.assertEqual(log.read_bytes(), before)
        log.rename(self.base / "original.md")
        self.cli("init", "--title", "New run")
        self.assertEqual(self.stored()["title"], "New run")
        self.assertEqual(self.stored()["checks"], [])

    def test_damaged_ledger_rejected_with_recovery_guidance(self):
        evidence = self.capture("installed")
        valid = self.stored()
        # Both syntax errors and valid JSON with the wrong shape need a recovery path.
        broken = [b'{"checks":[', b"[]", json.dumps(dict(valid, checks={})).encode(),
                  json.dumps(dict(valid, checks=[{}])).encode()]
        for payload in broken:
            for args in (("status",), ("init",), ("record_fix", "--check-id", "install", "--description", "Rebuilt"),
                         ("record_check", "--check-id", "install", "--evidence-path", evidence)):
                with self.subTest(payload=payload, action=args[0]):
                    self.ledger.write_bytes(payload)
                    result = self.cli(*args, expected=1)
                    self.assertEqual(result["status"], "error")
                    self.assertIn("ledger", result["error"].lower())
                    self.assertRegex(result["error"].lower(), r"repair|restor|recover|correct|backup|back up|rename|move")
                    self.assertEqual(self.ledger.read_bytes(), payload)

    def test_named_retry_keeps_history_and_rejects_missing_ids(self):
        first = self.capture("first attempt")
        fresh = self.capture("second attempt")
        history = [self.check("install", first, "FAIL"), self.check("other", fresh),
                   self.check("install", fresh)]
        self.assertEqual(self.stored()["checks"], history)
        report = self.cli("revalidate")
        self.assertEqual((report["checks_passed"], report["checks_total"]), (2, 2))
        original = self.ledger.read_bytes()
        for args in ((), ("--check-id", " \t ")):
            with self.subTest(args=args):
                result = self.cli("record_check", "--outcome", "PASS", "--evidence-path", fresh, *args, expected=1)
                self.assertRegex(result["error"].lower(), r"check[ _-]?id")
                self.assertEqual(self.ledger.read_bytes(), original)

    def test_preexisting_blank_id_does_not_count_as_pass(self):
        self.check("install", self.capture("installed"))
        ledger = self.stored()
        ledger["checks"][0]["id"] = "  "
        self.ledger.write_text(json.dumps(ledger), encoding="utf-8")
        result = self.cli("revalidate", expected=1)
        self.assertIn(result["status"], ("fail", "error"))
        self.assertEqual(result.get("checks_passed", 0), 0)

    def test_corrupt_history_does_not_replace_the_log_or_reuse_a_pass(self):
        self.check("install", self.capture("installed"))
        self.assertEqual(self.cli("finalize")["status"], "pass")
        log = self.ledger.with_name("UAT-LOG.md")
        original, rendered = self.ledger.read_bytes(), log.read_bytes()
        self.ledger.write_bytes(b'{"schema":')
        for action in ("verify_ears", "finalize", "revalidate"):
            report = self.cli(action, expected=1)
            self.assertIn("ledger", report["error"].lower())
            self.assertEqual(log.read_bytes(), rendered)
            self.assertEqual(self.ledger.read_bytes(), b'{"schema":')
        self.assertFalse(self.uat_gate()["pass"])
        self.ledger.write_bytes(original)
        self.assertFalse(self.uat_gate()["pass"])
        self.assertEqual(self.cli("revalidate")["status"], "pass")
        self.assertTrue(self.uat_gate()["pass"])

    def uat_gate(self):
        cmd = self.command()[:-1] + ["ship", "preflight", "--allow-dirty"]
        p = subprocess.run(cmd, cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=15)
        self.assertEqual(p.returncode, 1, p.stderr)
        return next(c for c in json.loads(p.stdout)["checks"] if c["name"] == "head_receipt_uat")

    def test_incompatible_fields_cannot_be_saved_over(self):
        self.check("install", self.capture("installed"))
        valid = self.stored()
        for adjustment in ({"schema": "anvil.uat.v2"}, {"fixes": [None]}, {"last_fix_at": "now"},
                           {"checks": [dict(valid["checks"][0], req_ids=[{}])]},
                           {"checks": [dict(valid["checks"][0], outcome="unknown")]}):
            with self.subTest(keys=list(adjustment)):
                payload = json.dumps(dict(valid, **adjustment)).encode()
                self.ledger.write_bytes(payload)
                self.assertIn("ledger", self.cli("init", expected=1)["error"].lower())
                self.assertEqual(self.ledger.read_bytes(), payload)

    def test_last_fix_at_must_agree_with_retained_fix_rows(self):
        self.check("install", self.capture("original"))
        fix = ("record_fix", "--check-id", "install", "--description", "Rebuilt")
        self.cli(*fix)
        original = self.ledger.read_bytes()
        self.assertIn("install", self.cli("revalidate", expected=1)["invalid_evidence"])
        ledger = self.stored()
        self.assertEqual(len(ledger["fixes"]), 1)
        corrupted = json.dumps(dict(ledger, last_fix_at=0)).encode()
        for args in (("status",), ("revalidate",), fix):
            with self.subTest(action=args[0]):
                self.ledger.write_bytes(corrupted)
                self.assertIn("ledger", self.cli(*args, expected=1)["error"].lower())
                self.assertEqual(self.ledger.read_bytes(), corrupted)
        self.ledger.write_bytes(original)
        self.assertIn("install", self.cli("revalidate", expected=1)["invalid_evidence"])
        self.check("install", self.capture("verified rebuild"))
        self.assertEqual(self.cli("revalidate")["status"], "pass")

    @unittest.skipIf(os.name == "nt", "chmod does not remove Windows file read access")
    def test_unreadable_evidence_supersedes_pass_until_revalidated(self):
        evidence = self.capture("installed")
        self.check("install", evidence)
        self.assertEqual(self.cli("finalize")["status"], "pass")
        self.assertTrue(self.uat_gate()["pass"])
        path = self.repo / evidence
        mode = stat.S_IMODE(path.stat().st_mode)
        path.chmod(0)
        try:
            try:
                path.read_bytes()
            except PermissionError:
                pass
            else:
                self.skipTest("Current user can read the evidence despite chmod(0)")
            blocked = self.cli("revalidate", expected=1)
        finally:
            path.chmod(mode)
        self.assertFalse(self.uat_gate()["pass"])
        self.assertEqual(blocked["status"], "fail")
        self.assertIn("install", blocked["invalid_evidence"])
        self.assertEqual(self.cli("revalidate")["status"], "pass")
        self.assertTrue(self.uat_gate()["pass"])

    @unittest.skipIf(os.name == "nt", "chmod does not remove Windows directory write access")
    def test_ledger_writes_with_read_only_evidence_directory(self):
        evidence = self.capture("installed")
        folder = (self.repo / evidence).parent
        mode = stat.S_IMODE(folder.stat().st_mode)
        folder.chmod(0o555)
        try:
            try:
                with tempfile.TemporaryFile(dir=folder):
                    pass
            except PermissionError:
                pass
            else:
                self.skipTest("Current user can write to the evidence directory despite chmod(0o555)")
            with self.subTest(action="record_check"):
                entry = self.check("install", evidence)
                self.assertEqual(self.stored()["checks"], [entry])
            with self.subTest(action="record_fix"):
                self.cli("record_fix", "--check-id", "install", "--description", "Rebuilt")
                self.assertEqual([row["check_id"] for row in self.stored()["fixes"]], ["install"])
        finally:
            folder.chmod(mode)
        self.check("install", self.capture("verified rebuild"))
        self.assertEqual(self.cli("revalidate")["status"], "pass")

    def concurrent(self, operation):
        start = Barrier(WORKERS, timeout=15)

        def synchronized(index):
            start.wait()
            return operation(index)

        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            return list(pool.map(synchronized, range(WORKERS)))

    def test_concurrent_initializers_cannot_replace_another_run(self):
        self.ledger.rename(self.base / "archived.json")
        results = self.concurrent(lambda index: self.invoke("init", "--title", str(index), profile=index % 2))
        success = [index for index, (code, _) in enumerate(results) if code == 0]
        self.assertEqual(len(success), 1)
        self.assertEqual(self.stored()["title"], str(success[0]))
        for code, result in results:
            if code:
                self.assertIn("title", result["error"])

    def test_parallel_record_check_across_profiles(self):
        evidence = self.capture("shared evidence")
        outcomes = ("PASS", "BLOCKED", "FAIL")

        def record(index):
            return self.cli("record_check", "--check-id", str(index), "--outcome", outcomes[index % 3],
                            "--evidence-path", evidence, profile=index % 2)["check"]

        entries = self.concurrent(record)
        self.assertEqual(sorted(self.stored()["checks"], key=lambda row: row["id"]), entries)
        for profile in range(2):
            report = self.cli("revalidate", expected=1, profile=profile)
            self.assertEqual(report["checks_total"], WORKERS)
            self.assertEqual(report["checks_passed"], sum(row["outcome"] == "PASS" for row in entries))

    def test_racing_fix_retains_only_acknowledged_checks_in_order(self):
        before = self.capture("before fix")

        def update(index):
            if index == 0:
                return self.invoke("record_fix", "--check-id", "repair", "--description", "updated", profile=1)
            return self.invoke("record_check", "--check-id", str(index), "--outcome", "PASS",
                               "--evidence-path", before, profile=0)

        fix, *responses = self.concurrent(update)
        self.assertEqual(fix[0], 0, fix)
        ledger = self.stored()
        self.assertEqual([row["description"] for row in ledger["fixes"]], ["updated"])
        fixed_at = fix[1]["last_fix_at"]
        self.assertEqual(ledger["last_fix_at"], fixed_at)
        acknowledged = []
        for code, result in responses:
            if code == 0:
                row = result["check"]
                self.assertLessEqual(row["recorded_at"], fixed_at, row)
                acknowledged.append(row)
            else:
                self.assertEqual(code, 1, result)
                self.assertRegex(result["error"].lower(), r"fresh|predate|stale")
        self.assertCountEqual(ledger["checks"], acknowledged)
        fresh = self.check("repair", self.capture("after fix", profile=1))
        self.assertEqual(self.stored()["checks"], ledger["checks"] + [fresh])

    def assert_stale_capture(self, evidence):
        failed = self.check("install", evidence, "FAIL")
        before = self.ledger.read_bytes()
        result = self.cli("record_check", "--check-id", "other", "--outcome", "PASS",
                          "--evidence-path", evidence, expected=1)
        self.assertRegex(result["error"].lower(), r"fresh|predate|stale")
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(self.stored()["checks"], [failed])
        self.check("install", self.capture("verified rebuild"))
        self.assertEqual(self.cli("revalidate")["status"], "pass")

    def test_cli_capture_started_before_fix_remains_stale_after_finishing(self):
        ready = self.base / "ready"
        ready.mkdir()
        marker = "observed-before-fix"
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(self.cli, "capture_cli", "--cmd-args", sys.executable, "-c",
                                  CAPTURE_CHILD, str(ready), marker, "2")
            try:
                deadline = time.monotonic() + 10
                while not (ready / marker).exists():
                    self.assertLess(time.monotonic(), deadline, "CLI command never reached the barrier")
                    time.sleep(0.01)
                self.cli("record_fix", "--check-id", "install", "--description", "Rebuilt", profile=1)
            finally:
                (ready / "released").touch()
            captured = pending.result(timeout=10)
        self.assertEqual(captured["exit_code"], 0)
        self.assertEqual(captured["stdout_preview"].strip(), marker)
        self.assert_stale_capture(captured["evidence_path"])

    def test_touching_older_cli_capture_does_not_refresh_its_evidence(self):
        evidence = self.capture("original")
        fixed = self.cli("record_fix", "--check-id", "install", "--description", "Rebuilt")["last_fix_at"]
        os.utime(self.repo / evidence, (fixed + 10, fixed + 10))
        self.assert_stale_capture(evidence)

    def test_legacy_cli_capture_without_start_stamp_remains_usable(self):
        fixed = self.cli("record_fix", "--check-id", "install", "--description", "Rebuilt")["last_fix_at"]
        evidence = self.repo / "uat/evidence/cli-legacy.txt"
        evidence.parent.mkdir(exist_ok=True)
        content = (
            f"COMMAND: install\nEXIT_CODE: 0\nDURATION_MS: 1\nHEAD_SHA: {self.head}\n"
            "--- STDOUT ---\ninstalled\n\n--- STDERR ---\n\n"
        )
        evidence.write_bytes(content.encode("utf-8"))
        os.utime(evidence, (fixed + 10, fixed + 10))
        self.check("install", evidence.relative_to(self.repo).as_posix())
        report = self.cli("revalidate")
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["capture_heads"], [self.head])

    def test_concurrent_captures_keep_each_output_hash_and_clean_revision(self):
        ready = self.base / "ready"
        ready.mkdir()

        def capture(index):
            return self.cli("capture_cli", "--name", "same", "--cmd-args", sys.executable, "-c",
                            CAPTURE_CHILD, str(ready), f"worker-{index}", str(WORKERS), profile=index % 2)

        results = self.concurrent(capture)
        self.assertEqual(len({item["evidence_path"] for item in results}), WORKERS)
        for index, item in enumerate(results):
            self.assertEqual(item["exit_code"], 0, item)
            content = (self.repo / item["evidence_path"]).read_bytes()
            stdout = content.partition(b"--- STDOUT ---\n")[2].partition(b"\n--- STDERR ---")[0]
            self.assertEqual(stdout.strip(), f"worker-{index}".encode())
            self.assertEqual(hashlib.sha256(content).hexdigest(), item["sha256"])
            self.assertIn(f"\nHEAD_SHA: {self.head}\n".encode(), content)

    def test_capture_can_call_status_in_same_project(self):
        result = self.cli("capture_cli", "--timeout", "8", "--cmd-args", *self.command(), "status")
        self.assertEqual(result["exit_code"], 0, result)
        self.assertTrue(json.loads(result["stdout_preview"])["initialized"])
        self.check("nested-status", result["evidence_path"])
        report = self.cli("finalize")
        self.assertEqual(report["capture_heads"], [self.head])
        self.assertEqual(report["recorded_heads"], [self.head])

    def test_lock_timeout_and_recovery_after_worker_termination(self):
        before = self.ledger.read_bytes()
        script = """
import sys
from pathlib import Path
from server.engines.uat_storage import ledger_lock
with ledger_lock(Path.cwd()):
    print("ready", flush=True)
    sys.stdin.read()
"""
        with subprocess.Popen([sys.executable, "-c", script], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, cwd=self.repo, env=self.env) as child:
            try:
                stdout = child.stdout
                if stdout is None:
                    self.fail("Expected a stdout pipe from the ledger worker")
                self.assertEqual(stdout.readline().strip(), "ready")
                result = self.cli("record_fix", "--check-id", "install", "--description", "updated",
                                  profile=1, expected=1)
                self.assertIn("busy", result["error"].lower())
                self.assertEqual(self.ledger.read_bytes(), before)
            finally:
                child.kill()
                child.wait(timeout=5)
        self.cli("record_fix", "--check-id", "install", "--description", "updated")
        self.assertEqual(len(self.stored()["fixes"]), 1)
        self.assertEqual(self.git("status", "--porcelain", "-uall").strip(), "?? uat/ledger.json")
