"""Full-size results survive compact CLI and MCP responses (REQ-013, REQ-015)."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from server.common import MAX_RESPONSE_CHARS, cap_payload


class TestResultBudget(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)

    def compact(self, result: dict) -> dict:
        view = cap_payload(result, self.data)
        self.assertLessEqual(len(json.dumps(view, indent=2)), MAX_RESPONSE_CHARS)
        full = Path(view["_spilled_full_output"])
        self.assertEqual(json.loads(full.read_text(encoding="utf-8")), result)
        return view

    def test_successive_large_results_retain_every_original(self) -> None:
        paths = []
        for index in range(32):
            view = self.compact({"note": str(index) + " !" * 4000})
            paths.append(Path(view["_spilled_full_output"]))
        self.assertEqual(len(set(paths)), len(paths))
        for index, path in enumerate(paths):
            self.assertEqual(json.loads(path.read_text())["note"], str(index) + " !" * 4000)

    def test_large_changelog_is_explicitly_a_preview(self) -> None:
        report = {"status": "ok", "head_sha": "9" * 64, "since_sha": "6" * 64,
                  "commit_count": 300, "markdown": "- Change the payment form\n" * 300}
        view = self.compact(report)
        self.assertEqual(view["commit_count"], 300)
        self.assertEqual(view["head_sha"], report["head_sha"])
        self.assertTrue(view["markdown_truncated"])
        self.assertNotIn("markdown", view)
        self.assertIn("payment form", view["markdown_preview"])

    def test_multilingual_release_preview_keeps_both_endpoints(self) -> None:
        report = {"status": "ok", "head_sha": "9" * 64, "since_sha": "6" * 64,
                  "commit_count": 300, "markdown": "- 費用を表示する\n" * 300}
        view = self.compact(report)
        for key in ("head_sha", "since_sha", "commit_count"):
            self.assertEqual(view[key], report[key])
        self.assertTrue(view["markdown_truncated"])
        self.assertIn("費用", view["markdown_preview"])

    def test_long_feedback_page_can_resume_below_last_visible_id(self) -> None:
        rows = [{"id": i, "title": "Rebuild package", "evidence": "abc " * 500}
                for i in range(27, 2, -1)]
        page = self.compact({"items": rows, "next_before_id": 3})
        self.assertTrue(page["items"])
        self.assertEqual(page["next_before_id"], page["items"][-1]["id"])
        self.assertEqual(page["items"], rows[:len(page["items"])])
        self.assertEqual(page["items_truncated"], len(rows) - len(page["items"]))

        view = self.compact({"status": "ok", "open_feedback_count": 27, "open_feedback": rows[:5],
                             "receipts": {"plan": "a" * 7000}})
        self.assertEqual(view["open_feedback_count"], 27)
        self.assertEqual([x["id"] for x in view["open_feedback"]], [27, 26, 25, 24, 23])

    def test_single_oversized_entry_keeps_its_id_and_cursor(self) -> None:
        rows = [{"id": 4, "title": "A" * 12000}, {"id": 3, "title": "B"}]
        view = self.compact({"items": rows, "next_before_id": None})
        self.assertEqual([x["id"] for x in view["items"]], [4])
        self.assertTrue(view["items"][0]["truncated"])
        self.assertEqual(view["next_before_id"], 4)
