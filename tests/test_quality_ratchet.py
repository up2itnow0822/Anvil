"""Zero-mock tests for Boy-Scout diff-ratchet quality gate, clones, cycles, and PageRank repo_map (REQ-004)."""
from __future__ import annotations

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
            _git(repo, "config", "user.name", "Quality Test")
            _git(repo, "config", "user.email", "diff@example.invalid")
            _git(repo, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-m", "baseline")
            module = repo / "new folder" / "café -> parser.py"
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


if __name__ == "__main__":
    unittest.main()
