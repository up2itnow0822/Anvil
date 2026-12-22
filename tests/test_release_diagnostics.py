"""Preserve partial smoke output and check documented CLI options (REQ-007, REQ-012)."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from server.engines.market_audit import run_market_audit
from server.engines.ship_engine import run_ship_tool
from server.tool_inputs import SCHEMAS


class ReleaseDiagnostics(unittest.TestCase):
    def setUp(self) -> None:
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.folder = Path(root.name)
        self.project = self.folder / "project"
        self.project.mkdir()

    def test_slow_command_preserves_both_streams(self) -> None:
        child = ("import sys, time\n"
                 "print('checking report', flush=True)\n"
                 "print('preparing data', file=sys.stderr, flush=True)\n"
                 "time.sleep(30)")
        smoke = run_ship_tool("clean_room_smoke", str(self.project), timeout=1,
                              smoke_command=[sys.executable, "-c", child])
        self.assertEqual((smoke["status"], smoke["exit_code"]), ("fail", 124), smoke)
        self.assertIn("checking report", smoke["stdout_tail"])
        self.assertIn("preparing data", smoke["stderr_tail"])
        self.assertIn("Timed out", smoke["stderr_tail"])

    @unittest.skipUnless(os.name == "posix", "POSIX smoke process groups")
    def test_timeout_stops_the_smoke_process_group(self) -> None:
        marker = self.folder / "after-deadline"
        child = ("import pathlib, time; print('worker ready', flush=True); time.sleep(1.6); "
                 f"pathlib.Path({str(marker)!r}).write_text('finished')")
        runner = f"import subprocess, sys; subprocess.run([sys.executable, '-c', {child!r}])"
        smoke = run_ship_tool("clean_room_smoke", str(self.project), timeout=1,
                              smoke_command=[sys.executable, "-c", runner])
        self.assertEqual(smoke["exit_code"], 124, smoke)
        self.assertIn("worker ready", smoke["stdout_tail"])
        time.sleep(1.4)
        self.assertFalse(marker.exists(), "A smoke worker was still active after timeout.")

    def test_doc_flags_match_complete_source_options(self) -> None:
        source = self.project / "agenda.py"
        source.write_text(
            "import argparse\n"
            "p = argparse.ArgumentParser(allow_abbrev=False)\n"
            "p.add_argument('--dates-local', action='store_true')\n"
            "p.parse_args()\n", encoding="utf-8")
        (self.project / "run.sh").write_text("calendar --start=today\n", encoding="utf-8")
        missing = ("--dates", "--json", "--strict", "--version")
        supported = ("--dates-local", "--help")
        for flag in (*missing, *supported):
            command = subprocess.run([sys.executable, str(source), flag], capture_output=True, timeout=8)
            self.assertEqual(command.returncode, 0 if flag in supported else 2, flag)
        flags = (*missing, *supported, "--start")
        doc = "# Calendar\n\n" + "\n".join(f"Use `{flag}` for the agenda." for flag in flags)
        (self.project / "README.md").write_text(doc, encoding="utf-8")
        report = run_market_audit("audit", str(self.project), data_dir=self.folder / "state")
        findings = [row["message"] for row in report["findings"] if row["rule"] == "unverified-cli-flag"]
        self.assertEqual(len(findings), len(missing), findings)
        for flag in missing:
            self.assertTrue(any(f"`{flag}`" in line for line in findings), findings)

    def test_generated_help_is_advisory_and_fixture_options_do_not_count(self) -> None:
        (self.project / "tests").mkdir()
        (self.project / "tests" / "probe.py").write_text("flags = ['--help', '--fixture']\n")
        (self.project / "README.md").write_text("Use `--help` and `--fixture`.\n")
        source = self.project / "cli.py"
        for constructor in ("argparse.ArgumentParser", "optparse.OptionParser"):
            module = constructor.split(".")[0]
            source.write_text(f"import {module}\n{constructor}().parse_args()\n")
            output = subprocess.check_output([sys.executable, str(source), "--help"], timeout=8)
            self.assertIn(b"--help", output)
            report = run_market_audit("audit", str(self.project), data_dir=self.folder / "state")
            warnings = {f["rule"]: f["severity"] for f in report["findings"]}
            self.assertEqual(warnings["check-generated-help"], "low")
            self.assertEqual(warnings["unverified-cli-flag"], "high")

    def test_feedback_cursor_in_cli_help_and_mcp_schema(self) -> None:
        root = Path(__file__).resolve().parents[1]
        help_text = subprocess.check_output(
            [sys.executable, "-m", "server.cli", "state", "--help"], text=True, cwd=root, timeout=10,
        )
        self.assertRegex(help_text, r"(?m)^\s+--before-id BEFORE_ID")
        self.assertIn("before_id", SCHEMAS["anvil_state"]["properties"])
