# Carry acceptance evidence to a release commit

A release can have three distinct Git revisions. A command runs on a product commit, the team may record its result later, and GitHub may create another commit when the PR merges. Keep the full IDs. A reviewer assessing the release needs the final commit and tree.

## Recheck an existing ledger

Run these commands from the clean candidate with Anvil installed. Keep its data directory outside the checkout.

```sh
anvil uat revalidate
anvil ship review_scope
anvil ship preflight
```

Use `uat finalize` when creating the log. Use `uat revalidate` to verify the same ledger, latest checks, captures and requirements without rewriting that log. The original commands do not run again. Profiles sharing a checkout share the ledger. Each data directory has its own receipts. If evidence is unreadable, restore it and revalidate successfully in the profile used for preflight.

| Field | Meaning |
| --- | --- |
| `capture_heads` | Revisions stamped into valid, passing built-in captures. An unstamped external file contributes no revision. |
| `recorded_heads` | Revisions at which the latest checks were entered into the ledger. |
| `head_sha` | Candidate on which Anvil evaluated the evidence. |
| `tree_sha` | Git tree of that candidate, from `ship review_scope`. |

A records-only commit can preserve acceptance. A product change requires new captures. After a recorded fix, repeat every earlier passing check. Start the command or request after the fix. Anvil uses the capture's start time, falling back to file modification time for older or external evidence without that field.

Preserve evidence bytes across systems. If you track a failed attempt and a passing retry under `uat/evidence/`, each changed file must match the last digest recorded for its path. An unrelated file in that directory counts as a product change. Consider `uat/evidence/** -text` in `.gitattributes` before collecting tracked captures. For ignored evidence, restore the original files privately. A Markdown log alone cannot issue a receipt.

Anvil saves the ledger and log through an atomic rename. In Git it first tries the worktree's Git directory, then a temporary directory outside the worktree. If neither works on the same volume, it stages beside the target. After an interrupted save, check `git status`. If it lists an unfinished `uat/.ledger.json.*` or `uat/.UAT-LOG.md.*`, stop writers, inspect the file and move the confirmed partial copy outside the checkout. Check the original ledger and retry the interrupted operation.

Release checks read the committed specification and test references, even in a sparse checkout. Commit `SPEC.md` as a regular file if you use it. A symlink fails validation. The standalone `uat verify_ears` command previews working files during development. Keep the checkout complete for the actual journeys. A failed recheck on a different product revision does not cancel this candidate's evidence.

Quality and security receipts must belong to the final commit. Review all six local preflight checks and any warnings. `external_clearance` stays `not_evaluated`, even if all six pass.

## Test and describe the candidate

```sh
anvil ship review_scope
anvil ship clean_room_smoke
anvil ship changelog
```

1. Match both `head_sha` and `tree_sha` from smoke to the reviewed candidate. In Git, `source_scope` is `git_head` even when an edit is staged. Anvil reads committed blobs and their executable bits directly. Ignored files, local changes, Git history, installed dependencies and build products outside that tree do not travel with it. Symlinks, submodules, missing objects and ambiguous paths stop preparation. A source directory outside Git uses `directory` scope and cannot establish a release revision.
2. The command runs in a temporary copy with a temporary home. Host tools on PATH remain available. The host still controls network and process isolation. Use trusted projects and commands. For a custom smoke check, put the entire command last, for example `anvil ship clean_room_smoke --smoke-cmd python3 -m tests.smoke`. Explicit commands control their own exit status. Without a command, Anvil tries its own installer only when the Anvil manifest and installer are both present. It then prefers Python discovery for `pyproject.toml`, `npm test` for `package.json`, and Python discovery for a remaining `tests` directory. Automatic Python runs fail if every test is skipped or discovery finds none. Prepare dependencies in your explicit command if the committed tree needs a build first.

   The timeout applies to the command. Exit 124 retains the available output tails. On POSIX the runner terminates its own process group on timeout. Detached processes and children on Windows may outlive the command.
3. Read `since_sha` and `head_sha` on the changelog. Anvil uses the nearest reachable tag when available or covers the initial history. To select a specific base, pass `--since` and a commit or tag. The range excludes that base and includes HEAD. A valid empty range contains zero entries. Use a complete clone. A shallow checkout or unresolved reference produces an error.
4. Review the subjects for relevance before publishing. When a response contains `markdown_preview`, the full `markdown` lives in the local JSON at `_spilled_full_output`. Read the file on the host that ran Anvil or [retrieve the complete report by ID](../README.md#read-a-large-report-remotely). A later report has its own ID and path.

Neither a smoke run nor a changelog creates a release receipt. See [Git revision ranges](https://git-scm.com/docs/git-log), [Python test discovery](https://docs.python.org/3/library/unittest.html#test-discovery) and [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Provide an exact source copy

Use the inventory first. It counts paths by lowercased suffix, showing at most 32 common suffixes and collecting the remainder, extensionless files and unusual suffixes in `other_entries`. Symlink and gitlink counts overlap those totals. Inventory identifies files to consider. It does not measure review coverage.

For reviewers who cannot open the Git repository, use `anvil ship review_scope --export-source`. The MCP equivalent is `anvil_ship` with `{"action":"review_scope","export_source":true}`.

- The command requires a clean committed checkout even if preflight permits a dirty worktree. Git paths must be UTF-8.
- Anvil creates a new local ZIP under the data directory's `reviews` folder. It verifies the commit, file set, executable bits and each blob against Git before returning the path, byte size and SHA-256. A different Git or compression version may produce a different ZIP digest for the same tree.
- The archive contains every committed regular file, including dotfiles and tracked evidence. It excludes Git history, untracked files and uncommitted edits. Review what is committed before sharing. Anvil never uploads the ZIP.
- Export refuses symlinks, submodules, ambiguous names and archives where Git omits or changes committed files. Check `export-ignore`, `export-subst`, filters and explicit line-ending conversions. Preserve intentional exclusions. Use an approved source checkout if a complete ZIP is inappropriate. A Git LFS pointer is the tracked blob and does not supply the external payload.

## Check the independent report

Verify the received archive digest against a trusted copy of the export result. Match the review to both full Git IDs. Record the reviewer, completion date, included and excluded paths, languages, limitations, findings, dispositions and any follow-up verification. Keep sensitive details private. Resolve missing coverage and verify fixes against the resulting revision before making the project's release decision.

A build attestation establishes provenance. A reviewer must separately evaluate the agreed scope. See [GitHub's attestation guidance](https://docs.github.com/en/actions/concepts/security/artifact-attestations), [in-toto subject binding](https://github.com/in-toto/attestation/blob/main/spec/v1/statement.md) and [Git archive attributes](https://git-scm.com/docs/git-archive#_attributes).

## Reproduce the original failure

On Anvil `041590ff2b3b`, a fresh checkout of [KYA 2.5.0](https://github.com/up2itnow0822/Know-Your-Agent_KYA/commit/bb5c6c6350177ddbace14bb451aefbd633f0a8755c89155d67efe23a21902081) passed 12 checks covering 27 requirements. Finalization changed only the HEAD line of the committed log, causing the clean-tree gate to fail. The checkout's product revision was `2ec7f43f7aa4`. With revalidation, the same 12 checks pass and the log stays unchanged. The release remains subject to its own independent assessment. See the [receipt regressions](../tests/test_release_evidence.py) and [source export tests](../tests/test_review_scope.py).
