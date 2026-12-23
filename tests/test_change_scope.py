"""Scope planning against real Git inventories, text changes and tool transports."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from change_scope_fixtures import TASK, ScopeTestCase, text_lines


class TestChangeScope(ScopeTestCase):
    def test_private_indexes_preserve_loose_object_timestamps(self) -> None:
        """REQ-026: Adding candidates must not refresh the real repository's objects."""
        self.write("Guide", "First\n")
        self.write("Empty", "")
        self.commit()
        self.git("mv", "Guide", "Draft")
        self.write("Added", "Second\n")
        self.git("add", "Added")
        (self.repo / "Draft").rename(self.repo / "Manual")
        (self.repo / "Added").rename(self.repo / "Draft")
        watched = []
        for name in (":Empty", ":Draft", ":Added"):
            oid = self.git("rev-parse", name)
            obj = self.repo / ".git/objects" / oid[:2] / oid[2:]
            os.utime(obj, (1600000000, 1600000000))
            watched.append(obj)
        before = [obj.stat().st_mtime_ns for obj in watched]
        for estimate in (None, 1):
            with self.subTest(estimate=estimate):
                self.assert_scope(self.classification(estimate=estimate), "Tiny", 2, 1)
                self.assertEqual([obj.stat().st_mtime_ns for obj in watched], before)

    def test_inventory_counts_untracked_paths_with_spaces_and_ignored_siblings(self) -> None:
        """REQ-026: Git's ordinary status display must not collapse the inventory."""
        self.write(".gitignore", "*.scratch\n")
        self.commit()
        parent = "Watch exports/North Basin"
        self.write(f"{parent}/ignored output.scratch", text_lines(400))
        for start, end, track in ((0, 3, "Standard"), (3, 8, "Full")):
            for number in range(start, end):
                self.write(f"{parent}/Watch {number}.txt", "Harbor watch\n")
            with self.subTest(paths=end):
                inventory = self.git("ls-files", "--others", "--exclude-standard", "-z")
                self.assertEqual(len(inventory.split("\0")) - 1, end)
                self.assert_scope(self.classification(), track, end, end)
        self.git("config", "status.showUntrackedFiles", "no")
        self.assertEqual(self.git("status", "--short"), "")
        self.assert_scope(self.classification(), "Full", 8, 8)
        self.git("add", "--", "Watch exports")
        self.assert_scope(self.classification(), "Full", 8, 8)

    def test_rename_counts_once_and_deletion_counts_unterminated_last_line(self) -> None:
        """REQ-026 and REQ-027: a pure rename has zero LOC and a deletion has LOC."""
        self.write("Shift Guide.txt", "Local shift guidance\n")
        self.write("Old Notes.txt", "First note\nSecond note")
        self.commit()
        self.git("mv", "--", "Shift Guide.txt", "Shift Handover.txt")
        self.assertEqual(self.git("diff", "--cached", "--name-status", "-M").split()[0], "R100")
        with self.subTest(change="pure rename"):
            self.assert_scope(self.classification(), "Tiny", 1, 0)
        (self.repo / "Old Notes.txt").unlink()
        with self.subTest(change="rename and unstaged deletion"):
            self.assert_scope(self.classification(), "Tiny", 2, 2)
        self.git("add", "-u")
        self.assert_scope(self.classification(), "Tiny", 2, 2)

    def test_staged_rename_survives_a_complete_rewrite(self) -> None:
        """REQ-026: Git still reports a staged rename after the new file loses all similarity."""
        self.write("Guide", "First\nSecond\nThird\n")
        self.write("Notes", "Before\n")
        self.commit()
        self.git("mv", "Guide", "Revised")
        self.write("Revised", "One\nTwo\nThree\n")
        self.write("Notes", "After\n")
        self.assertIn("RM Guide -> Revised", self.git("status", "--short"))
        self.assert_scope(self.classification(), "Tiny", 2, 8)
        self.assert_scope(self.classification(estimate=8), "Tiny", 2, 8)
        # A new file under the old name counts separately.
        self.write("Guide", "Index\n")
        for intent in (False, True):
            with self.subTest(intent=intent):
                if intent:
                    self.git("add", "-N", "Guide")
                self.assert_scope(self.classification(), "Standard", 3, 9)
                self.assert_scope(self.classification(estimate=9), "Standard", 3, 9)

    def test_intent_to_add_reunites_a_staged_deletion_with_its_destination(self) -> None:
        """REQ-026: the move may be visible only in the comparison with HEAD."""
        self.write("Guide", "First\nSecond\nThird\n")
        self.write("Notes", "Before\n")
        self.commit()
        self.git("rm", "Guide")
        self.write("Revised", "First\nSecond\nThird\n")
        self.write("Notes", "After\n")
        for intent in (False, True):
            with self.subTest(intent=intent):
                if intent:
                    self.git("add", "-N", "Revised")
                self.assert_scope(self.classification(), "Tiny", 2, 3)
                self.assert_scope(self.classification(estimate=3), "Tiny", 2, 3)

    def test_plain_moves_use_git_similarity_without_touching_the_index(self) -> None:
        """REQ-026: moving a file in an editor and staging it should give the same scope."""
        self.write("Old guide.md", text_lines(200))
        self.commit()
        guide = self.repo / "New guide.md"
        (self.repo / "Old guide.md").rename(guide)
        index = self.repo / ".git/index"
        original = index.read_bytes()
        objects = self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
        self.assert_scope(self.classification(), "Tiny", 1, 0)
        self.assert_scope(self.classification(estimate=0), "Tiny", 1, 0)
        self.write(guide.name, text_lines(201))
        self.assert_scope(self.classification(), "Tiny", 1, 1)
        self.assertEqual(index.read_bytes(), original)
        self.assertEqual(self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)"), objects)
        self.git("add", "-A")
        self.assert_scope(self.classification(), "Tiny", 1, 1)
        guide.rename(self.repo / "Old guide.md")
        self.write("Old guide.md", text_lines(200))
        self.assert_scope(self.classification(), "Tiny", 1, 1)

    def test_two_moves_keep_one_identity_across_index_and_worktree(self) -> None:
        # Give a same-size edit the index timestamp. Git must compare its bytes
        # even when a private index is made later on a coarse-clock filesystem.
        self.git("config", "core.trustctime", "false")
        stamp = (1700000000, 1700000000)
        self.write("Origin", text_lines(40))
        self.write("Notes", "Initial\n")
        os.utime(self.repo / "Notes", stamp)
        self.commit()
        self.git("mv", "Origin", "Staged")
        os.utime(self.repo / ".git/index", stamp)
        self.write("Notes", "Changed\n")
        os.utime(self.repo / "Notes", stamp)
        self.assertEqual(self.git("--no-optional-locks", "diff", "--numstat", "HEAD", "--", "Notes"), "1\t1\tNotes")
        (self.repo / "Staged").rename(self.repo / "Final")
        self.assert_scope(self.classification(), "Tiny", 2, 2)
        (self.repo / "Final").rename(self.repo / "Origin")
        self.write("Origin", text_lines(41))
        self.assert_scope(self.classification(), "Tiny", 2, 3)
        self.write("Staged", "Separate file\n")
        self.assert_scope(self.classification(), "Standard", 3, 4)

    def test_worktree_moves_share_an_identity_with_staged_changes(self) -> None:
        self.write("Origin", text_lines(40))
        self.write("Notes", "Initial\n")
        self.commit()
        for added, intent, final, lines, staged_count in ((False, True, "Final", 2, 2), (False, True, "Origin", 2, 1),
                                                          (True, True, "Final", 42, 2), (True, False, "Final", 42, 2)):
            with self.subTest(added=added, intent=intent, final=final):
                self.git("reset", "--hard", "HEAD")
                if added:
                    self.write("Staged", text_lines(40))
                    self.git("add", "--", "Staged")
                else:
                    self.git("mv", "Origin", "Staged")
                (self.repo / "Staged").rename(self.repo / final)
                if intent:
                    self.git("add", "-N", "--", final)
                self.write("Notes", "Changed\n")
                self.assertEqual(self.git("ls-files", "--others", "--exclude-standard"), "" if intent else final)
                index = self.repo / ".git/index"
                original = index.read_bytes()
                objects = self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
                self.assert_scope(self.classification(), "Tiny", 2, lines)
                self.assert_scope(self.classification(estimate=2), "Tiny", 2, 2)
                self.assertEqual(index.read_bytes(), original)
                self.assertEqual(self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)"), objects)
                self.git("add", "-A")
                self.assert_scope(self.classification(), "Tiny", staged_count, lines)
                self.assert_scope(self.classification(estimate=2), "Tiny", staged_count, 2)

    def test_provided_lines_do_not_hide_a_limit_on_file_identification(self) -> None:
        with (self.repo / "Original").open("wb") as handle:
            handle.truncate(8 * 1024 * 1024 + 1)
        self.commit()
        (self.repo / "Original").rename(self.repo / "Moved")
        result = self.classification(estimate=2)
        self.assert_incomplete(result, "rename|move")
        self.assertEqual(result["estimated_loc"], 2)
        self.git("add", "-A")
        self.assert_scope(self.classification(estimate=2), "Tiny", 1, 2)

    def test_display_limits_do_not_expand_edited_moves_into_deletions_and_additions(self) -> None:
        for index in range(3):
            self.write(f"before {index}", text_lines(100).replace("Watch", f"Log {index}"))
        self.commit()
        for index in range(3):
            self.git("mv", f"before {index}", f"after {index}")
            self.write(f"after {index}", text_lines(101).replace("Watch", f"Log {index}"))
        self.git("add", "-A")
        self.git("config", "diff.renameLimit", "1")
        self.git("config", "status.renameLimit", "1")
        self.assert_scope(self.classification(), "Standard", 3, 3)
        self.assert_scope(self.classification(estimate=1), "Standard", 3, 1)

    def test_text_thresholds_from_two_actually_changed_paths(self) -> None:
        """REQ-027: known text counts cross both documented LOC thresholds."""
        for name in ("Local Guide.txt", "Watch Notes.txt"):
            self.write(name, "Baseline\n")
        self.commit()
        for total, track in ((50, "Tiny"), (51, "Standard"), (299, "Standard"), (300, "Full")):
            first = total // 2
            self.write("Local Guide.txt", "Baseline\n" + text_lines(first - 1))
            self.git("add", "--", "Local Guide.txt")
            self.write("Local Guide.txt", "Baseline\n" + text_lines(first))
            self.write("Watch Notes.txt", "Baseline\n" + text_lines(total - first))
            with self.subTest(total=total):
                self.assert_scope(self.classification(), track, 2, total)

    def test_staged_and_net_worktree_counts_take_the_larger_total(self) -> None:
        """REQ-027: divergent staged and worktree changes must not be summed."""
        self.write("Staged Notes.txt", "Baseline\n")
        self.write("Local Notes.txt", "Baseline\n")
        self.commit()
        self.write("Staged Notes.txt", "Baseline\n" + text_lines(55))
        self.git("add", "--", "Staged Notes.txt")
        self.write("Staged Notes.txt", "Baseline\n")
        for net, expected in ((61, 61), (49, 55)):
            self.write("Local Notes.txt", "Baseline\n" + text_lines(net))
            with self.subTest(net=net):
                self.assert_scope(self.classification(), "Standard", 2, expected)

    def test_explicit_plans_and_explicit_zero_ignore_unrelated_inventory(self) -> None:
        """REQ-026 and REQ-027: supplied inputs win over unrelated worktree changes."""
        self.write("Standalone detail.txt", text_lines(51))
        self.commit()
        self.write("Standalone detail.txt", text_lines(351))
        planned = ["Planned page A.txt", "Planned page B.txt"]
        extra = [f"Additional page {number}.txt" for number in range(1, 7)]
        for files, estimate, track in (([], 0, "Tiny"), (planned, 50, "Tiny"),
                                       (planned, 51, "Standard"), (planned, 299, "Standard"),
                                       (planned, 300, "Full"), (planned + ["Third.txt"], 0, "Standard"),
                                       (planned + extra[:5], 0, "Standard"), (planned + extra, 0, "Full")):
            with self.subTest(files=len(files), estimate=estimate):
                self.assert_scope(self.classification(files=files, estimate=estimate), track, len(files), estimate)
        self.assert_scope(self.classification(estimate=0), "Tiny", 1, 0)

    def test_a_planned_file_list_without_a_line_estimate_sizes_by_file_count_and_keywords(self) -> None:
        self.write("Watch plans.txt", text_lines(301))
        planned = ["Watch plans.txt"] + [f"Future plan {index}.txt" for index in range(7)]
        for count, task, track in ((0, TASK, "Tiny"), (2, TASK, "Tiny"), (3, TASK, "Standard"),
                                   (7, TASK, "Standard"), (8, TASK, "Full"),
                                   (1, "Add a workflow", "Standard"), (1, "Plan the migration", "Full")):
            with self.subTest(count=count, task=task):
                result = self.classification(task=task, files=planned[:count])
                self.assert_scope(result, track, count, 0, complete=False)
                reasons = " ".join(result["reasons"]).casefold()
                self.assertIn("no line estimate supplied", reasons)
                self.assertIn("listed files and task keywords", reasons)
                self.assertNotIn("50 lines", reasons)
                self.assertNotIn("partial", reasons)

    def test_explicit_planned_paths_are_not_read(self) -> None:
        """REQ-027: a planned filename does not authorize reading it for an estimate."""
        self.commit()
        outside = self.root / "Outside notes.txt"
        outside.write_text(text_lines(301), encoding="utf-8")
        fixture = Path(__file__).with_name("change_scope_fixtures.py")
        result = self.execute(sys.executable, "-B", str(fixture), str(outside))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_scope(json.loads(result.stdout), "Tiny", 1, 0, complete=False)

    def assert_unborn_text(self) -> None:
        self.write("Draft Watch.txt", text_lines(51).rstrip("\n"))
        with self.subTest(staged=False):
            self.assert_scope(self.classification(), "Standard", 1, 51)
        self.git("add", "--", "Draft Watch.txt")
        with self.subTest(staged=True):
            self.assert_scope(self.classification(), "Standard", 1, 51)

    def test_text_before_first_sha1_commit(self) -> None:
        """REQ-027: SHA-1 initial changes have a measurable text baseline."""
        self.assert_unborn_text()

    def test_text_before_first_sha256_commit(self) -> None:
        """REQ-027: SHA-256 initial changes do not require a SHA-1 empty tree."""
        self.repo = self.root / "sha256 project"
        self.repo.mkdir()
        self.init_repo(self.repo, "sha256")
        self.assert_unborn_text()

    def test_renamed_path_and_new_unusual_names_keep_literal_boundaries(self) -> None:
        """REQ-026: Git's path separators are independent of OS line endings."""
        self.write("Before.txt", "Same\n")
        self.commit()
        unusual = "Näme -> file" if os.name != "nt" else "Näme with spaces"
        self.git("mv", "--", "Before.txt", unusual)
        self.write("tab\tand\nnewline" if os.name != "nt" else "a path.txt", "Two\nlines")
        self.assert_scope(self.classification(), "Tiny", 2, 2)

    def test_replacement_under_the_same_name_is_one_incomplete_path(self) -> None:
        """REQ-027: never sum deletion and recreation as a net diff."""
        self.write("Guide", text_lines(53))
        self.commit()
        self.git("rm", "-q", "--", "Guide")
        self.write("Guide", text_lines(53))
        result = self.classification()
        self.assert_incomplete(result, "replacement")
        self.assertEqual((result["touched_file_count"], result["estimated_loc"]), (1, 53))

    def test_size_limit_preserves_known_lines_and_explicit_estimates(self) -> None:
        """REQ-027: large untracked data does not silently qualify for Tiny."""
        self.commit()
        self.write("small.txt", "Two\nlines")
        with (self.repo / "large.txt").open("wb") as handle:
            handle.truncate(9 * 1024 * 1024)
        result = self.classification()
        self.assert_incomplete(result, "limit")
        self.assertEqual(result["estimated_loc"], 2)
        self.assert_scope(self.classification(estimate=0), "Tiny", 2, 0)

    def test_binary_scope_is_incomplete(self) -> None:
        """REQ-027: binary contents need a user estimate or a larger track."""
        self.commit()
        (self.repo / "scan.bin").write_bytes(b"header\0raw payload\n")
        with self.subTest(staged=False):
            self.assert_incomplete(self.classification(), r"binary")
        self.git("add", "--", "scan.bin")
        self.assert_incomplete(self.classification(), r"binary")

    def test_git_declared_binary_is_incomplete_before_and_after_staging(self) -> None:
        self.write(".gitattributes", "*.asset binary\nordinary.asset diff\n")
        self.commit()
        basename = "tab\tand\nNäme.asset" if os.name != "nt" else "Asset Näme with spaces.asset"
        binary = f"Watch exports/{basename}"
        self.write(binary, text_lines(301))
        self.write("ordinary.asset", "Two\nlines")
        for staged in (False, True):
            with self.subTest(staged=staged):
                if staged:
                    self.git("add", "--", binary, "ordinary.asset")
                result = self.classification()
                self.assert_scope(result, "Standard", 2, 2, complete=False)
                self.assert_incomplete(result, "binary")

    def test_named_binary_driver_applies_before_and_after_staging(self) -> None:
        self.write(".gitattributes", "*.dat diff=harbor\n")
        self.commit()
        self.git("config", "diff.harbor.binary", "true")
        self.write("Measurement.dat", text_lines(300))
        self.write("Caption", "Two\nlines")
        for staged in (False, True):
            with self.subTest(staged=staged):
                if staged:
                    self.git("add", "-A")
                self.assert_scope(self.classification(), "Standard", 2, 2, complete=False)

    def test_unmerged_scope_is_incomplete(self) -> None:
        """REQ-027: an unresolved merge cannot provide a trustworthy LOC estimate."""
        self.write("Watch Guide.txt", "Baseline\n")
        self.commit()
        self.git("checkout", "-qb", "other-watch")
        self.write("Watch Guide.txt", "Other watch\n")
        self.commit("Other watch")
        self.git("checkout", "-q", "main")
        self.write("Watch Guide.txt", "Main watch\n")
        self.commit("Main watch")
        result = self.execute("git", "merge", "--no-edit", "other-watch")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.git("ls-files", "-u"))
        self.assert_incomplete(self.classification(), r"unmerged|conflict")

    def test_wording_uses_genuine_terms_and_explains_the_selected_track(self) -> None:
        """REQ-028: ordinary copy edits and actual lifecycle tasks size differently."""
        cases = (
            ("Correct the author credit", "Tiny", ""), ("Update the launcher wording", "Tiny", ""),
            ("Correct the v1.0.7 guide title", "Tiny", ""),
            ("Deliver v1.0.", "Full", r"v1\.0"),
            ("Cut v1.0.0", "Full", r"v1\.0\.0"),
            ("Fix capitalization in the heading", "Tiny", ""), ("Implement an API for the harbor log", "Standard", r"\bapi\b"),
            ("Require authentication for watch supervisors", "Standard", r"\bauth(?:entication)?\b"),
            ("Add an authenticated route", "Standard", r"\bauthenticated\b"),
            ("Limit watch updates to authorized operators", "Standard", r"\bauthorized\b"),
            ("Only allow authorised supervisors", "Standard", r"\bauthorised\b"),
            ("Connect the watch sign-in with OAuth", "Standard", r"\boauth\b"),
            ("Check OAuth2 tokens", "Standard", r"\boauth2\b"),
            ("Refresh AuthN for the harbor log", "Standard", r"\bauthn\b"),
            ("Document AuthZ in the operator runbook", "Standard", r"\bauthz\b"),
            ("Launch Harbor Watch for the first time", "Full", r"\blaunch\b"),
            ("Perform the migration for watch records", "Full", r"\bmigration\b"),
        )
        for task, track, reason in cases:
            with self.subTest(task=task):
                result = self.classification(task=task, files=["Watch Guide.txt"], estimate=2)
                self.assertEqual(result["track"], track, result)
                if reason:
                    self.assertRegex(" ".join(result["reasons"]).casefold(), reason)

    def test_cli_and_stdio_agree_for_inferred_and_explicit_plans(self) -> None:
        """REQ-026 and REQ-027: public transports preserve presence and meaning."""
        self.commit()
        self.git("config", "status.showUntrackedFiles", "no")
        self.write("Nested examples/Long draft.txt", text_lines(51))
        inferred = self.cli("--task", TASK)
        self.assertEqual(inferred, self.stdio())
        planned = self.cli("--task", TASK, "--estimated-loc", "0", "--files")
        self.assertEqual(planned, self.stdio(files=[], estimated_loc=0))
        with self.subTest(action="explicit empty plan"):
            self.assert_scope(planned, "Tiny", 0, 0)
        without_estimate = self.cli("--task", TASK, "--files", "Short draft.txt")
        self.assertEqual(without_estimate, self.stdio(files=["Short draft.txt"]))
        self.assert_scope(without_estimate, "Tiny", 1, 0, complete=False)
        self.assert_scope(inferred, "Standard", 1, 51)
