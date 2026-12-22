# Carry acceptance evidence to a release commit

A release can have three distinct Git revisions. A command runs on a product commit, the team may record its result later, and GitHub may create another commit when the PR merges. Keep the full IDs. A reviewer assessing the release needs the final commit and tree.

## Recheck an existing ledger

Run these commands from the clean candidate with Anvil installed. Keep its data directory outside the checkout.

```sh
anvil uat revalidate
anvil ship review_scope
anvil ship preflight
```

Use `uat finalize` when creating the log. Use `uat revalidate` to verify the same ledger, latest checks, captures and requirements without rewriting that log. Both record the outcome in local state. A failed recheck replaces the earlier result for preflight. The original commands do not run again.

| Field | Meaning |
| --- | --- |
| `capture_heads` | Revisions stamped into valid, passing built-in captures. An unstamped external file contributes no revision. |
| `recorded_heads` | Revisions at which the latest checks were entered into the ledger. |
| `head_sha` | Candidate on which Anvil evaluated the evidence. |
| `tree_sha` | Git tree of that candidate, from `ship review_scope`. |

A records-only commit can preserve acceptance. A product change requires new captures. After a recorded fix, repeat every earlier passing check. Preserve evidence bytes across systems. For projects that track captures, consider `uat/evidence/** -text` in `.gitattributes` before collecting them. For ignored evidence, restore the original files privately. A Markdown log alone cannot issue a receipt.

Release checks read the committed specification and test references, even in a sparse checkout. Commit `SPEC.md` as a regular file if you use it. A symlink fails validation. The standalone `uat verify_ears` command previews working files during development. Keep the checkout complete for the actual journeys. A failed recheck on a different product revision does not cancel this candidate's evidence.

Quality and security receipts must belong to the final commit. Review all six local preflight checks and any warnings. `external_clearance` stays `not_evaluated`, even if all six pass.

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
