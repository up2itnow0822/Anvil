"""Zero-mock tests for Boy-Scout diff-ratchet quality gate, clones, cycles, and PageRank repo_map (REQ-004)."""
from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from server.engines.quality import run_quality_check
from server.engines.repo_map import run_repo_map


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


class TestQualityRatchetAndMap(unittest.TestCase):
    def test_brownfield_ratchet_allows_legacy_touch_but_blocks_worsening(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "user.email", "test@anvil.local")
            _git(repo, "config", "user.name", "Anvil Test")

            # Commit a pre-existing high-complexity legacy function
            legacy = "def legacy_fn(x):\n" + "".join(f"    if x == {i}:\n        return {i}\n" for i in range(15)) + "    return -1\n"
            (repo / "legacy.py").write_text(legacy, encoding="utf-8")
            _git(repo, "config", "commit.gpgsign", "false")
            _git(repo, "add", "legacy.py")
            _git(repo, "commit", "-m", "init legacy")

            # Touch legacy.py with a harmless comment: MUST NOT block (queued as legacy_debt)
            (repo / "legacy.py").write_text("# harmless touch\n" + legacy, encoding="utf-8")
            res1 = run_quality_check(cwd=str(repo), scope="diff", data_dir=repo / ".data", record_receipt=True)
            self.assertEqual(res1["counts"]["blocking_medium"], 0)
            self.assertGreaterEqual(res1["counts"]["legacy_debt_queued"], 1)

            # Now WORSEN complexity in legacy_fn: Boy-Scout ratchet MUST flag it!
            worsened = legacy.replace("return -1\n", "if x == 99:\n        return 99\n    return -1\n")
            (repo / "legacy.py").write_text(worsened, encoding="utf-8")
            res2 = run_quality_check(cwd=str(repo), scope="diff", data_dir=repo / ".data", record_receipt=True)
            self.assertGreaterEqual(res2["counts"]["blocking_medium"], 1)

    def test_diff_scans_new_directories_and_literal_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "core.precomposeunicode", "true")
            _git(repo, "config", "user.name", "Quality Test")
            _git(repo, "config", "user.email", "diff@example.invalid")
            _git(repo, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "baseline")
            module = repo / "new folder" / "cafe\u0301 -> parser.py"
            module.parent.mkdir()
            module.write_text("if (\n", encoding="utf-8")
            for phase in ("untracked", "committed"):
                with self.subTest(phase=phase):
                    if phase == "committed":
                        _git(repo, "add", ".")
                        _git(repo, "-c", "commit.gpgsign=false", "commit", "-m", "new module")
                    base = "HEAD^" if phase == "committed" else None
                    result = run_quality_check(cwd=td, scope="diff", base_ref=base, record_receipt=False)
                    self.assertEqual(result["scope"], "diff")
                    self.assertEqual(result["files_scanned"], 1)
                    self.assertIn("syntax-error", {f["rule"] for f in result["findings"]})

    def test_diff_reads_git_spelling_for_legacy_debt(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "core.precomposeunicode", "true")
            _git(repo, "config", "user.name", "Quality Test")
            _git(repo, "config", "user.email", "diff@example.invalid")
            _git(repo, "config", "commit.gpgsign", "false")
            module = repo / "cafe\u0301.py"
            legacy = "def legacy(value):\n" + "".join(f"    if value == {i}:\n        return {i}\n" for i in range(15))
            module.write_text(legacy + "    return -1\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "commit", "-m", "existing debt")
            module.write_text(legacy + "    return -2\n", encoding="utf-8")

            for base_ref in (None, "HEAD^"):
                with self.subTest(base_ref=base_ref):
                    if base_ref:
                        _git(repo, "commit", "-am", "edit existing file")
                    result = run_quality_check(cwd=td, base_ref=base_ref, record_receipt=False)
                    self.assertEqual((result["scope"], result["files_scanned"]), ("diff", 1), result)
                    self.assertFalse(any(d["rule"] == "complexity" for d in result["findings"]))
                    self.assertIn((module.name, "complexity"), [(d["file"], d["rule"]) for d in result["legacy_debt"]])

    def test_diff_keeps_distinct_unicode_files_separate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            composed = repo / "caf\u00e9.py"
            composed.write_text("if (\n", encoding="utf-8")
            decomposed = repo / "cafe\u0301.py"
            if decomposed.exists():
                self.skipTest("This filesystem resolves the two names to the same entry.")
            _git(repo, "config", "core.precomposeunicode", "false")
            _git(repo, "config", "user.name", "Quality Test")
            _git(repo, "config", "user.email", "diff@example.invalid")
            _git(repo, "config", "commit.gpgsign", "false")
            _git(repo, "add", "--", composed.name)
            _git(repo, "commit", "-m", "unmodified module")
            decomposed.write_text("amount = 1\n", encoding="utf-8")
            result = run_quality_check(cwd=td, record_receipt=False)
            self.assertEqual((result["scope"], result["files_scanned"]), ("diff", 1), result)
            self.assertNotEqual(result["status"], "fail", result)

            _git(repo, "add", "--", decomposed.name)
            _git(repo, "commit", "-m", "distinct second module")
            composed.unlink()
            result = run_quality_check(cwd=td, record_receipt=False)
            self.assertEqual((result["scope"], result["files_scanned"]), ("diff", 0), result)

    @unittest.skipIf(os.name == "nt", "Windows does not support file names containing carriage returns.")
    def test_diff_preserves_line_breaks_with_git_color_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            _git(repo, "config", "color.status", "always")
            _git(repo, "config", "color.diff", "always")
            _git(repo, "-c", "user.name=Quality", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "baseline")
            name = "draft\r\n parser.py"
            (repo / name).write_text("if (\n", encoding="utf-8")
            for base_ref in (None, "HEAD^"):
                with self.subTest(base_ref=base_ref):
                    if base_ref:
                        _git(repo, "add", ".")
                        _git(repo, "-c", "user.name=Quality", "-c", "user.email=test@example.invalid",
                             "-c", "commit.gpgsign=false", "commit", "-m", "syntax error")
                    result = run_quality_check(cwd=td, base_ref=base_ref, record_receipt=False)
                    self.assertEqual((result["scope"], result["files_scanned"]), ("diff", 1), result)
                    self.assertIn((name, "syntax-error"), [(d["file"], d["rule"]) for d in result["findings"]])

    def test_invalid_base_uses_full_scope_even_with_worktree_changes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            (repo / "invalid.py").write_text("if (\n", encoding="utf-8")
            _git(repo, "add", ".")
            _git(repo, "-c", "user.name=Quality", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-m", "committed syntax error")
            (repo / "README.md").write_text("# Project\n", encoding="utf-8")
            result = run_quality_check(cwd=td, base_ref="missing-base", record_receipt=False)
            self.assertEqual((result["scope"], result["files_scanned"]), ("full", 1), result)
            self.assertEqual(result["status"], "fail", result)

    def test_detects_import_cycles_clones_and_builds_pagerank_map(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            block = "\n".join([
                "def compute_metrics(items):",
                "    total_score = 0",
                "    for entry in items:",
                "        normalized_val = entry.get('value', 0) * 2 + 1",
                "        weighted_val = normalized_val + entry.get('weight', 1) * 3",
                "        if weighted_val > 10:",
                "            total_score += weighted_val - 5",
                "        else:",
                "            total_score += weighted_val + 2",
                "    return total_score",
            ])
            (repo / "a.py").write_text("from b import helper_b\n\n" + block + "\n", encoding="utf-8")
            (repo / "b.py").write_text("from a import compute_metrics\n\ndef helper_b():\n    return 1\n\n" + block.replace("compute_metrics", "compute_metrics_dup") + "\n", encoding="utf-8")
            (repo / "AGENTS.md").write_text("# Contract\nSee `a.py`.\n", encoding="utf-8")

            q = run_quality_check(cwd=str(repo), scope="full", data_dir=repo / ".data", record_receipt=True)
            rules = {f["rule"] for f in q["findings"]}
            self.assertIn("import-cycle", rules)
            self.assertIn("duplicate-block", rules)

            rm = run_repo_map(cwd=str(repo))
            self.assertEqual(rm["status"], "ok")
            self.assertEqual(rm["dox_chain"], ["AGENTS.md"])
            self.assertEqual(rm["total_source_files"], 2)

    def test_ts_brace_language_complexity_and_nesting_detection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            ts_code = (
                "export function deepHandler(a: number) {\n"
                "  if (a > 1) {\n    if (a > 2) {\n      if (a > 3) {\n        if (a > 4) {\n          if (a > 5) {\n"
                "            if (a > 6 && a < 99 || a === 7 || a === 8 || a === 9 || a === 10 || a === 11) { return a; }\n"
                "          }\n        }\n      }\n    }\n  }\n  return 0;\n}\n"
            )
            (repo / "handler.ts").write_text(ts_code, encoding="utf-8")
            q = run_quality_check(cwd=str(repo), scope="full", data_dir=repo / ".data", record_receipt=False)
            rules = {f["rule"] for f in q["findings"]}
            self.assertIn("nesting-depth", rules)
            self.assertIn("complexity", rules)

    def test_path_overrides_enforce_stricter_per_directory_loc_limits(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            _git(repo, "init", "-b", "main")
            (repo / ".anvil.json").write_text(
                '{"quality":{"maxNewFileLoc":450,"pathOverrides":{'
                '"crates/":{"maxNewFileLoc":420},'
                '"crates/sk-mcp/":{"maxNewFileLoc":400}'
                '}}}\n',
                encoding="utf-8",
            )
            for rel, lines in (
                ("crates/sk-mcp/src/big.rs", 404),
                ("crates/sk-other/src/mid.rs", 410),
                ("top.rs", 430),
            ):
                target = repo / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("".join(f"// line {i}\n" for i in range(lines)), encoding="utf-8")
            result = run_quality_check(cwd=str(repo), scope="full", data_dir=repo / ".data", record_receipt=False)
            loc_hits = [(f["file"], f["message"]) for f in result["findings"] if f["rule"] == "file-loc"]
            self.assertEqual(len(loc_hits), 1, result)
            self.assertEqual(loc_hits[0][0], "crates/sk-mcp/src/big.rs")
            self.assertIn("budget <= 400", loc_hits[0][1])


if __name__ == "__main__":
    unittest.main()
