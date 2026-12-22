"""REQ-013 — release notes report complete Git ranges and reject uncertain history."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from server.engines.changelog import build_changelog


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, encoding="utf-8", timeout=10,
    ).stdout.strip()


class TestShipChangelog(unittest.TestCase):
    def setUp(self) -> None:
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.scratch = Path(scratch.name)
        self.repo = self.scratch / "project"
        self.repo.mkdir()
        _git(self.repo, "init", "-b", "main")
        for key, value in {
            "user.name": "Anvil Test",
            "user.email": "test@example.invalid",
            "commit.gpgsign": "false",
            "tag.gpgsign": "false",
        }.items():
            _git(self.repo, "config", key, value)
        self.base = self.commit("init: baseline")

    def commit(self, subject: str) -> str:
        _git(self.repo, "commit", "--allow-empty", "--allow-empty-message", "-m", subject)
        return _git(self.repo, "rev-parse", "HEAD")

    def assert_error(self, result: dict, text: str) -> None:
        self.assertEqual(result["status"], "error", result)
        self.assertIn(text, result["error"], result)
        self.assertNotIn("markdown", result)
        self.assertNotIn("commit_count", result)

    def test_annotated_tag_covers_all_43_commits(self) -> None:
        _git(self.repo, "tag", "-a", "v1.2.0-rc.1", "-m", "previous release")
        notes = [f"feat: add improvement {index:02}" for index in range(41)]
        notes.extend(["fix: recover sparse output", "document the café"])
        commits = {self.commit(note): note for note in notes}
        expected = {f"- {_git(self.repo, 'rev-parse', '--short', oid)} {note}" for oid, note in commits.items()}
        head = _git(self.repo, "rev-parse", "HEAD")
        for ref in (None, "v1.2.0-rc.1", self.base):
            with self.subTest(ref=ref):
                result = build_changelog(self.repo, ref)
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual(result["since"], ref or "v1.2.0-rc.1")
                self.assertEqual(result["since_sha"], self.base)
                self.assertEqual(result["head_sha"], head)
                self.assertEqual(result["commit_count"], 43)
                markdown = result["markdown"]
                entries = [line for line in markdown.splitlines() if line.startswith("- ")]
                self.assertCountEqual(entries, expected)
                self.assertNotIn("init: baseline", markdown)
                self.assertLess(markdown.index("### Added"), markdown.index("### Fixed"))
                self.assertLess(markdown.index("### Fixed"), markdown.index("### Changed"))

    def test_tagless_history_and_a_valid_empty_range(self) -> None:
        head = self.commit("")
        result = build_changelog(self.repo)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["since"], "initial")
        self.assertIsNone(result["since_sha"])
        self.assertEqual(result["head_sha"], head)
        self.assertEqual(result["commit_count"], 2)
        self.assertIn("### Changed", result["markdown"])
        _git(self.repo, "tag", "current")
        for ref in (None, "HEAD", head):
            with self.subTest(ref=ref):
                empty = build_changelog(self.repo, ref)
                self.assertEqual(empty["status"], "ok", empty)
                self.assertEqual(empty["since"], ref or "current")
                self.assertEqual(empty["since_sha"], head)
                self.assertEqual(empty["head_sha"], head)
                self.assertEqual(empty["commit_count"], 0)
                self.assertNotIn("###", empty["markdown"])

    def test_invalid_or_ambiguous_base_needs_an_explicit_commit(self) -> None:
        head = self.commit("update docs")
        _git(self.repo, "branch", "shared")
        _git(self.repo, "tag", "shared", self.base)
        for ref in ("unknown-base", "", "--all", "HEAD..HEAD", "HEAD^{tree}", "shared"):
            with self.subTest(ref=ref):
                self.assert_error(build_changelog(self.repo, ref), "single Git commit")
        for ref in ("refs/tags/shared", "HEAD^"):
            with self.subTest(ref=ref):
                result = build_changelog(self.repo, ref)
                self.assertEqual(result["status"], "ok", result)
                self.assertEqual(result["since_sha"], self.base)
                self.assertEqual(result["head_sha"], head)
                self.assertEqual(result["commit_count"], 1)
        self.assertEqual(build_changelog(self.repo)["since_sha"], self.base)

    def test_non_git_and_shallow_repositories_are_rejected(self) -> None:
        non_repo = self.scratch / "non-git"
        non_repo.mkdir()
        self.assert_error(build_changelog(non_repo), "Git commit")
        _git(non_repo, "init", "-b", "unborn")
        self.assert_error(build_changelog(non_repo), "Git commit")

        self.commit("fix: preserve sufficient history")
        clone = self.scratch / "shallow"
        _git(self.scratch, "clone", "--depth=1", self.repo.as_uri(), str(clone))
        for ref in (None, "HEAD"):
            with self.subTest(ref=ref):
                self.assert_error(build_changelog(clone, ref), "complete Git history")
        _git(clone, "fetch", "--unshallow")
        self.assertEqual(build_changelog(clone)["commit_count"], 2)

    def test_failed_git_traversal_does_not_return_partial_notes(self) -> None:
        self.commit("fix: handle missing history")
        result = build_changelog(self.repo, self.base)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["commit_count"], 1)
        missing = self.repo / ".git" / "objects" / self.base[:2] / self.base[2:]
        missing.unlink()
        self.assert_error(build_changelog(self.repo), "Git")

    def test_legacy_grafts_cannot_hide_history(self) -> None:
        head = self.commit("update docs")
        _git(self.repo, "config", "advice.graftFileDeprecated", "false")
        (self.repo / ".git" / "info" / "grafts").write_text(f"{head}\n", encoding="ascii")
        self.assertEqual(_git(self.repo, "rev-list", "--count", "HEAD"), "1")
        result = build_changelog(self.repo)
        self.assertEqual(result["status"], "ok", result)
        self.assertEqual(result["commit_count"], 2)

    def test_cli_and_mcp_return_the_same_complete_notes_and_errors(self) -> None:
        head = self.commit("fix: preserve the full entry " + "details " * 800)
        data = str(self.scratch / "data")
        for since, status in ((self.base, "ok"), ("missing-ref", "error")):
            with self.subTest(since=since):
                cli = subprocess.run(
                    [sys.executable, "-B", "-m", "server.cli", "--cwd", str(self.repo),
                     "--data-dir", data, "ship", "changelog", "--since", since],
                    capture_output=True, encoding="utf-8", timeout=15,
                )
                self.assertEqual(cli.returncode, int(status == "error"), cli.stdout + cli.stderr)
                request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": "anvil_ship",
                    "arguments": {"action": "changelog", "cwd": str(self.repo), "since": since},
                }}
                mcp = subprocess.run(
                    [sys.executable, "-B", "-m", "server.mcp_server", "--data-dir", data],
                    input=json.dumps(request) + "\n", check=True,
                    capture_output=True, encoding="utf-8", timeout=15,
                )
                mcp_result = json.loads(mcp.stdout)["result"]
                self.assertEqual(mcp_result["isError"], status == "error")
                for result in (json.loads(cli.stdout), mcp_result["structuredContent"]):
                    self.assertEqual(result["status"], status, result)
                    if status == "error":
                        self.assert_error(result, "single Git commit")
                    else:
                        self.assertTrue(result["markdown_truncated"])
                        self.assertNotIn("markdown", result)
                        spill = Path(result["_spilled_full_output"])
                        full = json.loads(spill.read_text(encoding="utf-8"))
                        self.assertEqual(full["head_sha"], head)
                        self.assertEqual(full, build_changelog(self.repo, self.base))
