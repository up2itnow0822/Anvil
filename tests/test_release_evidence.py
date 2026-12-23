"""Regression tests for release receipts and black-box acceptance evidence (REQ-009)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

from server.engines.quality import run_quality_check
from server.engines.security import run_security_scan
from server.engines.ship_engine import run_ship_tool
from server.engines.uat_ledger import run_uat_tool
from server.state_db import StateDB


class TestReleaseEvidence(unittest.TestCase):
    def setUp(self) -> None:
        workspace = tempfile.TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.repo = Path(workspace.name) / "project"
        self.repo.mkdir()
        self.data_dir = Path(workspace.name) / "state"
        self.options = {"cwd": str(self.repo), "data_dir": self.data_dir}
        files = {
            ".gitignore": "uat/evidence/\n",
            "README.md": "# Readiness CLI\n",
            "LICENSE": "MIT\n",
            "CHANGELOG.md": "# Changelog\n",
            "SPEC.md": "- REQ-READY: The CLI reports readiness.\n",
            "app.py": "print('ready')\n",
        }
        for name, contents in files.items():
            (self.repo / name).write_text(contents, encoding="utf-8")

    def git(self, *arguments: str) -> str:
        return subprocess.run(
            ["git", *arguments], cwd=self.repo, check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip()

    def commit(self, message: str, *paths: str) -> str:
        self.git("add", "--", *paths)
        self.git("-c", "commit.gpgsign=false", "commit", "-m", message)
        return self.git("rev-parse", "HEAD")

    def uat(self, action: str, **options: Any) -> dict[str, Any]:
        return run_uat_tool(action, **self.options, **options)

    def start_uat(self) -> str:
        self.git("init", "-b", "main")
        self.git("config", "user.email", "uat@example.invalid")
        self.git("config", "user.name", "Release Test")
        head = self.commit("Initial CLI", ".")
        self.assertEqual(self.uat("init")["status"], "ok")
        return head

    def record(self, name: str, expected: str = "ready") -> Path:
        capture = self.uat("capture_cli", name=name, command=[sys.executable, "app.py"])
        self.assertEqual(capture["exit_code"], 0, capture)
        outcome = "PASS" if capture["stdout_preview"].strip() == expected else "FAIL"
        entry = self.uat(
            "record_check", check_id="readiness", outcome=outcome,
            evidence_path=capture["evidence_path"], req_ids=["REQ-READY"],
        )
        self.assertEqual(entry["status"], "ok", entry)
        return self.repo / capture["evidence_path"]

    def stage_quality_and_security(self) -> None:
        self.assertEqual(run_quality_check(scope="full", **self.options)["status"], "pass")
        self.assertEqual(run_security_scan(include_tier1=False, **self.options)["status"], "pass")

    def test_new_code_requires_fresh_acceptance_evidence(self) -> None:
        self.start_uat()
        self.record("initial")
        self.assertEqual(self.uat("finalize")["status"], "pass")

        (self.repo / "app.py").write_text("print('ready for requests')\n", encoding="utf-8")
        candidate = self.commit("Update the readiness message", "app.py")
        self.assertEqual(self.uat("finalize")["status"], "fail")

        self.record("changed", expected="ready for requests")
        result = self.uat("finalize")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["head_sha"], candidate)

    def test_capture_cannot_be_relabelled_after_a_code_change(self) -> None:
        self.start_uat()
        capture = self.uat("capture_cli", name="original", command=[sys.executable, "app.py"])
        (self.repo / "app.py").write_text("print('new version')\n", encoding="utf-8")
        self.commit("Change product before recording", "app.py")
        renamed = "uat/evidence/renamed.txt"
        (self.repo / capture["evidence_path"]).rename(self.repo / renamed)
        result = self.uat("record_check", check_id="late", outcome="PASS", evidence_path=renamed)
        self.assertEqual(result["status"], "error")
        self.assertIn("fresh evidence", result["error"])

    def test_uncommitted_product_cannot_supply_a_release_capture(self) -> None:
        self.start_uat()
        product = self.repo / "app.py"
        original = product.read_bytes()
        product.write_text("print('temporary')\n", encoding="utf-8")
        capture = self.uat("capture_cli", name="temporary", command=[sys.executable, "app.py"])
        product.write_bytes(original)
        result = self.uat("record_check", check_id="dirty", outcome="PASS", evidence_path=capture["evidence_path"])
        self.assertEqual(result["status"], "error")

    def test_committed_capture_must_match_the_finalized_ledger(self) -> None:
        self.start_uat()
        evidence = self.record("tracked")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        self.git("add", "-f", evidence.relative_to(self.repo).as_posix())
        self.commit("Track evidence with the ledger", "uat")
        self.stage_quality_and_security()
        self.assertEqual(run_ship_tool("preflight", **self.options)["status"], "pass")
        (self.repo / "uat/extra.py").write_text("print('new product file')\n", encoding="utf-8")
        self.commit("Change source under uat", "uat")
        self.stage_quality_and_security()
        self.assertEqual(run_ship_tool("preflight", **self.options)["status"], "fail")

    def test_a_tracked_retry_can_retain_its_matching_historical_evidence(self) -> None:
        self.start_uat()
        initial = self.record("first", expected="other")
        latest = self.record("retry")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        self.git("add", "-f", latest.relative_to(self.repo).as_posix())
        self.commit("Latest result", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "pass")
        self.git("add", "-f", initial.relative_to(self.repo).as_posix())
        self.commit("Include the original failed capture", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "pass")
        self.assertEqual(self.uat("verify_ears")["status"], "pass")
        self.assertEqual(self.git("status", "--porcelain"), "")

        original = initial.read_bytes()
        initial.write_bytes(original + b"unrecorded edit")
        self.commit("Replace historical artifact", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        initial.write_bytes(original)
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        self.commit("Restore committed history", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "pass")
        extra = initial.with_name("unrelated.py")
        extra.write_text("print('unrelated')", encoding="utf-8")
        self.git("add", "-f", extra.relative_to(self.repo).as_posix())
        self.commit("Add an unrelated file in the evidence directory", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "fail")

    def test_preflight_rechecks_local_evidence_after_finalization(self) -> None:
        self.start_uat()
        capture = self.record("initial")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        self.commit("Store UAT results", "uat")
        self.stage_quality_and_security()
        capture.write_text("Different capture", encoding="utf-8")
        preflight = run_ship_tool("preflight", **self.options)
        self.assertEqual(preflight["status"], "fail", preflight)

    def test_fix_requires_fresh_acceptance_evidence_at_same_head(self) -> None:
        head = self.start_uat()
        self.record("before-fix")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        fix = self.uat("record_fix", check_id="readiness", description="Restarted the test environment")
        self.assertEqual(fix["status"], "ok")
        self.assertEqual(self.uat("finalize")["status"], "fail")

        self.record("after-fix")
        result = self.uat("finalize")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["head_sha"], head)

    def test_ears_rejects_missing_or_changed_evidence(self) -> None:
        self.start_uat()
        evidence = self.record("initial")
        original = evidence.read_bytes()
        self.assertEqual(self.uat("verify_ears")["status"], "pass")

        with self.subTest(evidence="changed"):
            evidence.write_bytes(original + b"Different output\n")
            changed = self.uat("verify_ears")
            self.assertEqual(changed["uncovered"], ["REQ-READY"])
            self.assertEqual(changed["status"], "fail")
        with self.subTest(evidence="missing"):
            evidence.unlink()
            missing = self.uat("verify_ears")
            self.assertEqual(missing["uncovered"], ["REQ-READY"])
            self.assertEqual(missing["status"], "fail")

    def test_preflight_rejects_receipt_after_committed_failed_recheck(self) -> None:
        self.start_uat()
        self.record("initial")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        self.commit("Record acceptance", "uat")

        self.record("recheck", expected="ready for requests")
        self.commit("Record a failed acceptance recheck", "uat/ledger.json")
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.stage_quality_and_security()

        preflight = run_ship_tool("preflight", **self.options)
        self.assertEqual(preflight["status"], "fail", preflight)
        checks = {check["name"]: check["pass"] for check in preflight["checks"]}
        self.assertFalse(checks["head_receipt_uat"])

    def test_preflight_accepts_generated_uat_commit(self) -> None:
        tested_head = self.start_uat()
        self.record("initial")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        release_head = self.commit("Record acceptance", "uat")
        self.assertNotEqual(tested_head, release_head)
        self.stage_quality_and_security()

        preflight = run_ship_tool("preflight", **self.options)
        self.assertEqual(preflight["status"], "pass", preflight)
        self.assertEqual(preflight["head_sha"], release_head)
        self.assertEqual(len(preflight["checks"]), 6)
        self.assertEqual(preflight["external_clearance"], "not_evaluated")
        self.assertIn("local", preflight["summary"].lower())

    def test_revalidate_issues_a_fresh_receipt_without_rewriting_history(self) -> None:
        tested = self.start_uat()
        evidence = self.record("ready")
        initial = self.uat("finalize")
        log = self.repo / initial["log_path"]
        original = log.read_bytes()
        self.git("add", "-f", evidence.relative_to(self.repo).as_posix())
        candidate = self.commit("Commit results", "uat")
        self.assertNotEqual(tested, candidate)
        self.options["data_dir"] = self.data_dir.parent / "fresh"
        result = self.uat("revalidate")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["head_sha"], candidate)
        self.assertEqual(result["recorded_heads"], [tested])
        self.assertFalse(result["log_written"])
        self.assertEqual(initial["ledger_digest"], result["ledger_digest"])
        self.assertEqual(log.read_bytes(), original)
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.stage_quality_and_security()
        self.assertEqual(run_ship_tool("preflight", **self.options)["status"], "pass")

        capture = evidence.read_bytes()
        evidence.write_bytes(capture + b"changed")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        evidence.write_bytes(capture)
        failed = run_ship_tool("preflight", **self.options)
        self.assertFalse(next(c["pass"] for c in failed["checks"] if c["name"] == "head_receipt_uat"))
        self.assertEqual(log.read_bytes(), original)
        self.assertEqual(self.uat("revalidate")["status"], "pass")
        (self.repo / "app.py").write_text("print('new')\n", encoding="utf-8")
        self.commit("Change the product", "app.py")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        self.assertEqual(log.read_bytes(), original)

    def test_revalidation_distinguishes_captured_and_recorded_revisions(self) -> None:
        tested = self.start_uat()
        capture = self.uat("capture_cli", name="before", command=[sys.executable, "app.py"])
        (self.repo / "CHANGELOG.md").write_text("# Release notes\n", encoding="utf-8")
        recorded = self.commit("Update release notes", "CHANGELOG.md")
        self.uat("record_check", check_id="before", outcome="PASS",
                 evidence_path=capture["evidence_path"], req_ids=["REQ-READY"])
        result = self.uat("revalidate")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["capture_heads"], [tested])
        self.assertEqual(result["recorded_heads"], [recorded])

    def test_receipts_cannot_credit_temporarily_relaxed_requirements(self) -> None:
        self.start_uat()
        spec = self.repo / "SPEC.md"
        original = spec.read_bytes()
        stricter = original + b"- REQ-MISSING: Uncovered new requirement.\n"
        spec.write_bytes(stricter)
        self.commit("Extend contract", "SPEC.md")
        self.record("current")
        self.commit("Record results", "uat/ledger.json")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        spec.write_bytes(original)
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        self.assertEqual(self.uat("verify_ears")["status"], "pass")
        self.uat("finalize")
        spec.write_bytes(stricter)
        self.commit("Record log", "uat/UAT-LOG.md")
        self.stage_quality_and_security()
        preflight = run_ship_tool("preflight", **self.options)
        self.assertEqual(preflight["status"], "fail", preflight)
        self.assertEqual([c["name"] for c in preflight["checks"] if not c["pass"]], ["head_receipt_uat"])

    def test_missing_ledger_revalidation_invalidates_an_earlier_receipt(self) -> None:
        self.start_uat()
        self.record("ready")
        self.commit("Record results", "uat/ledger.json")
        self.assertEqual(self.uat("revalidate")["status"], "pass")
        ledger = self.repo / "uat/ledger.json"
        original = ledger.read_bytes()
        ledger.unlink()
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        ledger.write_bytes(original)
        self.stage_quality_and_security()
        self.assertEqual(run_ship_tool("preflight", **self.options)["status"], "fail")

    def test_legacy_windows_evidence_paths_survive_a_records_only_commit(self) -> None:
        tested = self.start_uat()
        evidence = self.record("cross-platform")
        path = self.repo / "uat/ledger.json"
        ledger = json.loads(path.read_text(encoding="utf-8"))
        check = ledger["checks"][-1]
        check["evidence_path"] = check["evidence_path"].replace("/", "\\")
        path.write_text(json.dumps(ledger), encoding="utf-8")
        self.git("add", "-f", evidence.relative_to(self.repo).as_posix())
        self.commit("Record Windows acceptance results", "uat")
        result = self.uat("revalidate")
        self.assertEqual(result["status"], "pass", result)
        self.assertEqual(result["capture_heads"], [tested])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_ignored_local_tests_cannot_supply_release_coverage(self) -> None:
        self.start_uat()
        spec = self.repo / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b"- REQ-EXTRA: covered by the local test\n")
        self.commit("New requirement", "SPEC.md")
        self.record("ready")
        self.git("config", "core.excludesFile", str(self.data_dir.parent / "ignores"))
        (self.data_dir.parent / "ignores").write_text("test_local.py\n", encoding="utf-8")
        extra = self.repo / "test_local.py"
        extra.write_text("def test_extra():  # REQ-EXTRA\n    assert 1 + 1 == 2\n", encoding="utf-8")
        self.assertEqual(self.uat("revalidate")["ears"]["uncovered"], ["REQ-EXTRA"])
        self.git("add", "-f", "test_local.py")
        self.commit("Include the test in the product", "test_local.py")
        self.record("with-test")
        self.assertEqual(self.uat("revalidate")["status"], "pass")

    def test_preflight_requires_a_real_git_head(self) -> None:
        db = StateDB(self.data_dir)
        # A previous Anvil version could store receipts for an unpacked source directory.
        for stage in ("quality", "security", "uat"):
            db.record_receipt(self.repo.resolve(), stage, "pass", "Previously passed", {}, head_sha="NO_GIT_HEAD")

        preflight = run_ship_tool("preflight", **self.options)
        self.assertEqual(preflight["status"], "fail", preflight)
        checks = {check["name"]: check["pass"] for check in preflight["checks"]}
        self.assertFalse(checks["git_clean"])

    def test_sparse_checkout_cannot_skip_a_committed_spec(self) -> None:
        self.start_uat()
        spec = self.repo / "SPEC.md"
        spec.write_bytes(spec.read_bytes() + b"- REQ-MISSING: verify this too.\n")
        self.commit("Add a requirement", "SPEC.md")
        self.record("ready")
        self.commit("Record results", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        self.git("sparse-checkout", "set", "--no-cone", "/*", "!/SPEC.md")
        self.assertFalse(spec.exists())
        self.assertEqual(self.git("status", "--porcelain"), "")
        self.assertEqual(self.uat("revalidate")["ears"]["uncovered"], ["REQ-MISSING"])

    def test_failed_revalidation_on_different_product_does_not_hide_main(self) -> None:
        self.start_uat()
        self.record("ready")
        self.assertEqual(self.uat("finalize")["status"], "pass")
        self.commit("Record results", "uat")
        self.stage_quality_and_security()
        self.assertEqual(run_ship_tool("preflight", **self.options)["status"], "pass")
        self.git("switch", "-c", "different")
        (self.repo / "app.py").write_bytes(b"print('later')\n")
        self.commit("Different product", "app.py")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        self.git("switch", "main")
        self.assertEqual(run_ship_tool("preflight", **self.options)["status"], "pass")

    def test_commit_cannot_substitute_a_link_name_for_the_specification(self) -> None:
        self.start_uat()
        spec = self.repo / "SPEC.md"
        spec.rename(self.repo / "contract.md")
        spec.symlink_to("contract.md")
        self.commit("Link the specification", ".")
        self.record("ready")
        result = self.uat("revalidate")
        self.assertEqual(result["status"], "fail", result)
        self.assertIn("regular file", result["ears"]["error"])

    def test_release_ignores_an_untracked_local_specification(self) -> None:
        self.start_uat()
        self.git("rm", "--cached", "SPEC.md")
        (self.repo / ".gitignore").write_text("uat/evidence/\nSPEC.md\n", encoding="utf-8")
        self.commit("Project has no committed spec", ".gitignore")
        (self.repo / "SPEC.md").write_text("REQ-LOCAL\n", encoding="utf-8")
        self.record("ready")
        self.assertEqual(self.uat("verify_ears")["uncovered"], ["REQ-LOCAL"])
        self.assertEqual(self.uat("revalidate")["status"], "pass")

    def test_newer_failure_with_a_new_tracked_capture_overrides_earlier_receipt(self) -> None:
        self.start_uat()
        self.record("ready")
        self.uat("finalize")
        self.commit("Initial results", "uat")
        self.stage_quality_and_security()
        self.git("switch", "-c", "recheck")
        failed = self.record("failed", expected="different")
        self.git("add", "-f", failed.relative_to(self.repo).as_posix())
        self.commit("Publish failed recheck with evidence", "uat")
        self.assertEqual(self.uat("revalidate")["status"], "fail")
        self.git("switch", "main")
        preflight = run_ship_tool("preflight", **self.options)
        self.assertEqual([c["name"] for c in preflight["checks"] if not c["pass"]], ["head_receipt_uat"])
