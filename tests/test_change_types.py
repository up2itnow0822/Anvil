"""File identity and text estimates for links and reused paths on disk."""
from __future__ import annotations

from change_scope_fixtures import ScopeTestCase, text_lines


class TestChangeTypes(ScopeTestCase):
    def check_crossed_addition(self, final_name: str) -> None:
        self.write("Guide", "Introduction\n")
        for n in range(5):
            self.write(f"Note {n}", "Original\n")
        self.commit()
        self.git("mv", "Guide", "Pending")
        self.write("Added", "Separate chapter\n")
        self.git("add", "Added")
        (self.repo / "Pending").rename(self.repo / "Moving")
        (self.repo / "Added").rename(self.repo / "Pending")
        (self.repo / "Moving").rename(self.repo / final_name)
        for n in range(5):
            self.write(f"Note {n}", "Edited\n")
        for stage in ((), ("add", "-N", final_name), ("add", "-A")):
            if stage:
                self.git(*stage)
            with self.subTest(stage=stage):
                index = self.repo / ".git/index"
                before = index.read_bytes(), index.stat().st_mtime_ns
                objects = self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
                self.assert_scope(self.classification(), "Standard", 7, 11)
                self.assert_scope(self.classification(estimate=1), "Standard", 7, 1)
                self.assertEqual(before, (index.read_bytes(), index.stat().st_mtime_ns))
                self.assertEqual(objects, self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)"))

    def test_exchange_between_staged_addition_and_rename(self) -> None:
        """REQ-026: The addition keeps its identity at a rename's intermediate path."""
        self.check_crossed_addition("Added")

    def test_chain_between_staged_addition_and_rename(self) -> None:
        self.check_crossed_addition("Manual")

    def test_identical_sources_keep_two_destinations_in_either_order(self) -> None:
        """REQ-026: Git can pair identical files differently for each comparison."""
        self.write("A", "Same\n")
        self.write("B", "Same\n")
        self.commit()
        self.git("mv", "A", "P")
        self.git("mv", "B", "Q")
        (self.repo / "P").rename(self.repo / "A")
        (self.repo / "Q").rename(self.repo / "P")
        for name in ("A", "B"):
            if name == "B":
                (self.repo / "A").rename(self.repo / "B")
            with self.subTest(name=name):
                self.assert_scope(self.classification(), "Tiny", 2, 0)
                self.assert_scope(self.classification(estimate=1), "Tiny", 2, 1)

    def test_edits_with_copied_text_do_not_invent_an_extra_file(self) -> None:
        """REQ-026: Matching another file's old content must not orphan an edit."""
        self.write("Guide", "Guide text\n")
        self.write("Intro", "Intro text\n")
        self.write("Summary", "Summary text\n")
        for n in range(3):
            self.write(f"Note {n}", "Original\n")
        self.commit()
        self.git("mv", "Guide", "Pending")
        (self.repo / "Pending").unlink()
        self.write("Guide", "Replacement\n")
        self.write("Intro", "New text\n")
        self.write("Summary", "Intro text\n")
        for n in range(3):
            self.write(f"Note {n}", "Edited\n")
        self.assert_scope(self.classification(), "Standard", 7, 12)
        self.assert_scope(self.classification(estimate=1), "Standard", 7, 1)
        # Now all three original contents have distinct destinations.
        self.write("Intro", "Guide text\n")
        self.write("Guide", "Summary text\n")
        self.assert_scope(self.classification(), "Standard", 6, 12)
        self.assert_scope(self.classification(estimate=1), "Standard", 6, 1)

    def test_unrelated_tracked_edit_cannot_claim_a_missing_stage(self) -> None:
        """REQ-026: Identical text at another tracked name does not make it a rename."""
        self.write("Guide", "First\n")
        self.write("Existing", "Before\n")
        self.commit()
        self.git("mv", "Guide", "Pending")
        (self.repo / "Pending").unlink()
        self.write("Guide", "Replacement\n")
        for body in ("Other\n", "First\n"):
            self.write("Existing", body)
            with self.subTest(body=body):
                self.assert_scope(self.classification(), "Standard", 3, 4)
                self.assert_scope(self.classification(estimate=1), "Standard", 3, 1)

    def check_crossed_destinations(self, first: str) -> None:
        self.write("A", "First\n")
        self.write("B", "Second\n")
        self.commit()
        self.git("mv", "A", "P")
        self.git("mv", "B", "Q")
        (self.repo / "P").rename(self.repo / first)
        (self.repo / "Q").rename(self.repo / "P")
        for stage in ((), ("add", "-N", first)):
            if stage:
                self.git(*stage)
            with self.subTest(stage=stage):
                self.assertEqual(self.git("show", ":P"), "First")
                self.assertEqual(self.git("show", ":Q"), "Second")
                index = self.repo / ".git/index"
                stamp = (index.read_bytes(), index.stat().st_mtime_ns)
                objects = self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
                self.assert_scope(self.classification(), "Tiny", 2, 0 if first == "A" else 4)
                self.assert_scope(self.classification(estimate=1), "Tiny", 2, 1)
                self.assertEqual(stamp, (index.read_bytes(), index.stat().st_mtime_ns))
                self.assertEqual(objects, self.git("cat-file", "--batch-all-objects", "--batch-check=%(objectname)"))

    def test_restored_original_with_a_second_move_to_its_staged_name(self) -> None:
        """REQ-026: A return with identical bytes can disappear from the net diff."""
        self.check_crossed_destinations("A")

    def test_staged_files_cross_via_an_occupied_name(self) -> None:
        """REQ-026: Git may render the exchange as a deletion, edit and addition."""
        self.check_crossed_destinations("B")

    def check_occupied_destination(self, *, link: bool) -> None:
        self.write("Guide", text_lines(25))
        for n in range(6):
            self.write(f"Note {n}", "Before\n")
        self.commit()
        self.git("mv", "Guide", "Draft")
        (self.repo / "Draft").rename(self.repo / "Manual")
        if link:
            self._link("Draft")
        else:
            self.write("Draft", "Independent instructions\n")
        for n in range(6):
            self.write(f"Note {n}", "After\n")
        for stage in ((), ("add", "-N", "Manual"), ("add", "-A")):
            if stage:
                self.git(*stage)
            with self.subTest(stage=stage):
                self.assert_scope(self.classification(), "Full", 8, 12 if link else 13, complete=not link)
                self.assert_scope(self.classification(estimate=12), "Full", 8, 12)

    def test_text_reuses_the_staged_destination_after_a_second_move(self) -> None:
        """REQ-026: A new file can occupy a move's intermediate name."""
        self.check_occupied_destination(link=False)

    def test_link_reuses_the_staged_destination_after_a_second_move(self) -> None:
        self.check_occupied_destination(link=True)

    def check_name_exchange(self, targets: tuple[str, ...]) -> None:
        names = "ABC"[:len(targets)]
        for name in names:
            self.write(name, f"{name} source\n")
        for n in range(4):
            self.write(f"Note {n}", "Before\n")
        self.commit()
        for name in names:
            self.git("mv", name, "Pending " + name)
        for name, target in zip(names, targets):
            (self.repo / ("Pending " + name)).rename(self.repo / target)
        for n in range(4):
            self.write(f"Note {n}", "After\n")
        for stage in ((), ("add", "-N", *targets), ("add", "-A")):
            if stage:
                self.git(*stage)
            with self.subTest(stage=stage):
                files = len(names) + 4
                # An open chain loses its intermediate moves after full staging.
                measured = 2 * files
                if stage == ("add", "-A") and "Chapter" in targets:
                    files += 1
                self.assert_scope(self.classification(), "Standard", files, measured)
                self.assert_scope(self.classification(estimate=12), "Standard", files, 12)

    def test_two_staged_files_exchange_their_old_names(self) -> None:
        """REQ-026: Each tracked identity counts once across a rename cycle."""
        self.check_name_exchange(("B", "A"))

    def test_three_staged_files_rotate_their_old_names(self) -> None:
        self.check_name_exchange(("B", "C", "A"))

    def test_two_moves_share_a_single_intermediate_name(self) -> None:
        """REQ-026: Both exact renames are visible while the intermediate index exists."""
        self.check_name_exchange(("B", "Chapter"))

    def check_staged_name_reuse(self, *, link: bool, moved_again: bool) -> None:
        self.write("Guide", "Original\n")
        for n in range(6):
            self.write(f"Note {n}", "Before\n")
        self.commit()
        self.git("mv", "Guide", "Manual")
        if link:
            self._link("Guide")
        else:
            self.write("Guide", "Replacement\n")
        for n in range(6):
            self.write(f"Note {n}", "After\n")
        if moved_again:
            (self.repo / "Manual").rename(self.repo / "Chapter")
        else:
            (self.repo / "Manual").unlink()
        for intent in (False, True):
            if intent:
                self.git("add", "-N", "--", "Guide")
            with self.subTest(intent=intent):
                self.assertEqual(self.git("show", ":Manual"), "Original")
                self.assert_scope(self.classification(), "Full", 8, 14 - int(link) + int(moved_again),
                                  complete=not link)
                self.assert_scope(self.classification(estimate=12), "Full", 8, 12)
        self.git("add", "-A")
        if moved_again:
            self.assert_scope(self.classification(estimate=12), "Full", 8, 12)
        else:
            self.assert_scope(self.classification(estimate=12), "Standard", 7, 12)

    def test_absent_staged_destination_retains_distinct_text(self) -> None:
        """REQ-026: A staged move survives removal of its destination only on disk."""
        self.check_staged_name_reuse(link=False, moved_again=False)

    def test_absent_staged_destination_retains_distinct_link(self) -> None:
        self.check_staged_name_reuse(link=True, moved_again=False)

    def test_another_editor_move_does_not_absorb_the_replacement(self) -> None:
        self.check_staged_name_reuse(link=False, moved_again=True)

    def test_two_identical_copies_can_only_claim_a_move_once(self) -> None:
        """REQ-026: Adding a candidate can change Git's choice of destination."""
        self.write("Guide", "Original title\n")
        self.commit()
        self.git("mv", "Guide", "Manual")
        moved = self.repo / "Manual"
        self.write("Guide", "Original title\n")
        self.git("add", "-N", "--", "Guide")
        for destination in ("Chapter", "Volume"):
            moved = moved.rename(self.repo / destination)
            with self.subTest(destination=destination):
                self.assert_scope(self.classification(), "Tiny", 2, 1)
                self.assert_scope(self.classification(estimate=1), "Tiny", 2, 1)
        self.git("add", "-A")
        self.assert_scope(self.classification(), "Tiny", 1, 1)

    def test_abandoned_intent_does_not_reuse_a_staged_source(self) -> None:
        """REQ-026: Only a live replacement occupies a staged move's old name."""
        self.write("Guide", "Before\n")
        self.commit()
        self.git("mv", "Guide", "Manual")
        self.write("Guide", "Draft\n")
        self.git("add", "-N", "Guide")
        (self.repo / "Guide").unlink()
        for estimate in (None, 0):
            with self.subTest(estimate=estimate):
                self.assert_scope(self.classification(estimate=estimate), "Tiny", 1, 0)
        (self.repo / "Manual").unlink()
        self.assert_scope(self.classification(), "Tiny", 1, 1)

    def test_abandoned_intent_is_distinct_from_a_tracked_deletion(self) -> None:
        """REQ-026: An abandoned placeholder has no change against HEAD or the worktree."""
        self.write("Empty", "")
        self.commit()
        self.write("Draft", "New\n")
        self.git("add", "-N", "Draft")
        (self.repo / "Draft").unlink()
        for expected in (0, 1):
            if expected:
                (self.repo / "Empty").unlink()
            for estimate in (None, 0):
                with self.subTest(expected=expected, estimate=estimate):
                    self.assert_scope(self.classification(estimate=estimate), "Tiny", expected, 0)

    def test_abandoned_link_intent_has_no_lines_to_exclude(self) -> None:
        self._link("Tracked")
        self.commit()
        self._link("Draft")
        self.git("add", "-N", "Draft")
        (self.repo / "Draft").unlink()
        self.assert_scope(self.classification(), "Tiny", 0, 0)
        (self.repo / "Tracked").unlink()
        self.assert_scope(self.classification(), "Standard", 1, 0, complete=False)

    def test_unscanned_replacement_of_a_staged_deletion_with_editor_move(self) -> None:
        """REQ-026: An unscanned path and its moved former occupant count separately."""
        self.write("Guide", text_lines(99))
        for n in range(6):
            self.write(f"Page {n}", "Before\n")
        self.commit()
        self.git("rm", "Guide")
        with (self.repo / "Guide").open("wb") as handle:
            handle.truncate(8 * 1024 * 1024 + 1)
        self.assertEqual(self.classification()["touched_file_count"], 1)
        self.assert_scope(self.classification(estimate=12), "Tiny", 1, 12)
        self.write("Manual", "Separate notes\n" * 300)
        self.assert_scope(self.classification(estimate=300), "Full", 2, 300)
        self.write("Manual", text_lines(99))
        for n in range(6):
            self.write(f"Page {n}", "After\n")
        for estimate in (None, 12):
            with self.subTest(estimate=estimate):
                result = self.classification(estimate=estimate)
                self.assertEqual((result["track"], result["touched_file_count"]), ("Full", 8), result)
                self.assert_incomplete(result, "limit|move")
        self.git("add", "-A")
        self.assert_scope(self.classification(estimate=12), "Full", 8, 12)

    def test_symlink_scope_is_incomplete_without_measuring_its_target(self) -> None:
        """REQ-027: a link is not ordinary text in the worktree."""
        self.commit()
        outside = self.root / "fixture target.txt"
        outside.write_text(text_lines(301), encoding="utf-8")
        try:
            (self.repo / "Guide link.txt").symlink_to(outside)
        except (NotImplementedError, OSError):
            self.skipTest("This fixture cannot create a symbolic link")
        result = self.classification()
        self.assert_incomplete(result, r"symlink|symbolic link|non-regular")
        self.assertLess(result["estimated_loc"], 301, result)
        self.git("config", "core.symlinks", "true")
        for n in range(6):
            self.write(f"Note {n}", "First\n")
        self.commit("Track the link and notes")
        self.git("mv", "Guide link.txt", "Updated link.txt")
        for n in range(6):
            self.write(f"Note {n}", "First\nLast\n")
        self.assert_scope(self.classification(), "Standard", 7, 6, complete=False)
        self.assert_scope(self.classification(estimate=6), "Standard", 7, 6)
        # Changing the target exposes a separate deletion of the old link in Git.
        moved = self.repo / "Updated link.txt"
        moved.unlink()
        moved.symlink_to("Note 0")
        self.assert_scope(self.classification(), "Standard", 7, 6, complete=False)

    def test_reused_rename_source_counts_even_beyond_the_scan_limit(self) -> None:
        """REQ-026: A new file can reuse a rename source without sharing its identity."""
        self.write("Guide", "Local guidance\n")
        self.write("Notes", "Before\n")
        self.commit()
        self.git("mv", "Guide", "Manual")
        self.write("Notes", "After\n")
        with (self.repo / "Guide").open("wb") as handle:
            handle.truncate(8 * 1024 * 1024 + 1)
        for rewritten in (False, True):
            if rewritten:
                self.write("Manual", "Rewritten\n")
            for estimate in (None, 2):
                with self.subTest(rewritten=rewritten, estimate=estimate):
                    result = self.classification(estimate=estimate)
                    self.assertEqual(result["touched_file_count"], 3, result)
                    self.assert_incomplete(result, "limit|move")

    def test_moving_a_link_and_reusing_a_name_have_opposite_effects(self) -> None:
        """REQ-026: Renaming a link counts once. Adding a compatibility link counts twice."""
        self.prepare_link_move()
        for action in ((), ("add", "-N", "New link"), ("add", "-A")):
            if action:
                self.git(*action)
            self.check_link_count("Standard", 7)
        self.commit("Move link")
        self.git("mv", "Guide", "Manual")
        (self.repo / "Guide").symlink_to("Manual")
        for n in range(6):
            self.write(f"Note {n}", "New\n")
        for action in ((), ("add", "-N", "Guide"), ("add", "-A")):
            if action:
                self.git(*action)
            self.check_link_count("Full", 8)

    def _link(self, name: str) -> None:
        self.git("config", "core.symlinks", "true")
        try:
            (self.repo / name).symlink_to("Untracked target")
        except (NotImplementedError, OSError):
            self.skipTest("This fixture cannot create a symbolic link")

    def test_link_replaced_by_text_counts_additions_after_move(self) -> None:
        """REQ-027: A historical link must not suppress text at a reused path."""
        self._link("Guide")
        self.commit()
        self.git("mv", "Guide", "Retained link")
        self.write("Guide", text_lines(300))
        for action in ((), ("add", "-N", "Guide"), ("add", "-A")):
            if action:
                self.git(*action)
            with self.subTest(action=action):
                self.assert_scope(self.classification(), "Full", 2, 300, complete=False)
                self.assert_scope(self.classification(estimate=12), "Tiny", 2, 12)

    def test_regular_additions_and_deletions_survive_link_transitions(self) -> None:
        """REQ-027: Count only the regular side of each Git type change."""
        self._link("Original link")
        self.write("Original file", text_lines(149))
        self.commit()
        (self.repo / "Original link").unlink()
        self.write("Original link", text_lines(150))
        (self.repo / "Original file").unlink()
        self._link("Original file")
        self.assert_scope(self.classification(), "Standard", 2, 299, complete=False)
        self.git("add", "-A")
        self.assert_scope(self.classification(), "Standard", 2, 299, complete=False)
        self.write("Original link", text_lines(151))
        self.assert_scope(self.classification(), "Full", 2, 300, complete=False)
        # A staged link transition remains relevant after restoring the original file.
        (self.repo / "Original file").unlink()
        self.write("Original file", text_lines(149))
        self.assert_scope(self.classification(), "Standard", 2, 299, complete=False)

    def test_staging_a_link_does_not_hide_later_regular_edits(self) -> None:
        """REQ-027: The staged and working-tree file modes are independent."""
        self.write("Guide", text_lines(1))
        self.commit()
        (self.repo / "Guide").unlink()
        self._link("Guide")
        self.git("add", "Guide")
        (self.repo / "Guide").unlink()
        self.write("Guide", text_lines(301))
        self.assert_scope(self.classification(), "Full", 1, 300, complete=False)

    def test_a_staged_link_deletion_keeps_the_untracked_replacement(self) -> None:
        """REQ-027: A replacement at a deleted name can cross the Full threshold."""
        self._link("Guide")
        self.commit()
        self.git("rm", "Guide")
        self.write("Guide", text_lines(300))
        self.assert_scope(self.classification(), "Full", 1, 300, complete=False)
        self.assert_scope(self.classification(estimate=12), "Tiny", 1, 12)

    def test_staged_deletion_and_untracked_text_use_the_same_baseline(self) -> None:
        """REQ-027: Include replacement text in the net diff without summing the deletion."""
        self.write("Guide", text_lines(1))
        self.commit()
        self.git("rm", "Guide")
        self.write("Guide", text_lines(301))
        index = self.repo / ".git/index"
        before = index.read_bytes(), index.stat().st_mtime_ns
        self.assert_scope(self.classification(), "Full", 1, 300, complete=False)
        self.assertEqual((index.read_bytes(), index.stat().st_mtime_ns), before)
