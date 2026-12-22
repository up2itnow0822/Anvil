"""Exercise quality report parsing, complete path selection and optional tool behavior (REQ-010)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from server.engines.quality_adapters import file_batches, parse_report


class QualityReportTest(unittest.TestCase):
    def test_all_selected_paths_fit_bounded_batches(self) -> None:
        files = [Path("root") / ("é" * 94) / f"sample {i}.ts" for i in range(701)]
        batches = list(file_batches(files))
        self.assertGreater(len(batches), 1)
        self.assertTrue(all(batches))
        self.assertEqual([s for batch in batches for s in batch], list(map(str, files)))
        for batch in batches:
            self.assertLessEqual(sum(len(arg.encode()) + 3 for arg in batch), 16000)

    def test_truncated_or_unusable_reports_cannot_be_clean(self) -> None:
        for name, code, output in [
            ("ruff", 2, "[]"), ("ruff", 1, "[]"), ("ruff", 0, "not JSON"),
            ("ruff", 0, "[{}]"), ("eslint", 0, "[{}]"), ("eslint", 2, "[]"),
            ("biome", 0, "{}"), ("biome", 0, '{"diagnostics":[],"summary":{"diagnosticsNotPrinted":1}}'),
            ("pyright", 0, '{"generalDiagnostics":null}'), ("pyright", 0, "[1]"),
            ("tsc", 2, "Unexpected failure"), ("tsc", 124, ""), ("tsc", 127, ""),
        ]:
            with self.subTest(name=name, code=code, output=output):
                with self.assertRaises(ValueError):
                    parse_report(name, Path.cwd(), code, output)

    def test_compiler_reads_past_notes_and_retains_project_errors(self) -> None:
        text = "\n".join(["  detail"] * 40 + [
            "error TS6053: File 'missing.ts' not found.",
            "src/invoice.ts(4,2): error TS2322: Type mismatch.",
        ])
        issues = parse_report("tsc", Path.cwd(), 2, text)
        self.assertEqual([(i["rule"], i["line"]) for i in issues], [("tsc:TS6053", None), ("tsc:TS2322", 4)])

    def test_biome_old_and_current_report_fields(self) -> None:
        diagnostics = [
            {"category": "lint/a", "severity": "warning", "description": "A", "location": {"path": {"file": "a.ts"}}},
            {"category": "lint/b", "severity": "error", "message": "B",
             "location": {"path": "b.ts", "start": {"line": 3}}},
        ]
        issues = parse_report("biome", Path.cwd(), 1, json.dumps({"diagnostics": diagnostics}))
        self.assertEqual([(i["file"], i["message"]) for i in issues], [("a.ts", "A"), ("b.ts", "B")])
        self.assertEqual(issues[1]["line"], 3)

    def test_late_errors_survive_many_earlier_warnings(self) -> None:
        warnings = [{"severity": 1, "message": "first", "line": n} for n in range(1, 65)]
        reports = [{"filePath": "invoice.js", "messages": warnings + [{"severity": 2, "message": "late", "line": 65}]}]
        issues = parse_report("eslint", Path.cwd(), 1, json.dumps(reports))
        self.assertEqual((len(issues), issues[-1]["severity"], issues[-1]["line"]), (65, "high", 65))

    def test_no_installed_analyzer_is_a_valid_standard_library_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "project"
            repo.mkdir()
            (repo / "hello.py").write_text("message = 'hello'\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
            env = {"PATH": os.defpath, "HOME": str(root), "PYTHONDONTWRITEBYTECODE": "1"}
            proc = subprocess.run(
                [sys.executable, "-m", "server.cli", "--cwd", str(repo), "--data-dir", str(root / "state"),
                 "quality", "--scope", "full"],
                cwd=Path(__file__).resolve().parents[1], env=env, check=True, capture_output=True, text=True, timeout=30,
            )
            report = json.loads(proc.stdout)
            self.assertEqual(report["status"], "pass")
            self.assertEqual(report["tier1_runs"]["tsc"]["status"], "skipped")
            self.assertNotIn("tsc", report["tier1_tools_merged"])
