# Runtime

## Purpose
Expose the same engines through the CLI and MCP, and deliver lifecycle events to the correct host.

## Ownership
The runtime owns argument mapping, protocol framing, hook translation and SQLite state. The repository root defines the supported Python versions, tool count and platform rules.

## Local Contracts
- Define public tool inputs in `tool_inputs.py`. Use the same schemas for MCP discovery, CLI options and validation in `dispatch_tool`. Keep JSON-RPC stdout free of diagnostics.
- Use `ACTION_REQUIREMENTS` for action-specific CLI help, conditional MCP schemas and validation before engine writes. Check the executable separately from trailing command arguments, which can be empty.
- Preserve omitted values, explicit false and empty lists. Keep `data_dir` at the transport boundary. Pass child argument vectors through unchanged after the optional separator.
- Use `change_scope.py` for `state classify` only. Count literal Git paths once, including nested untracked files and rename destinations. Count a renamed symbolic link or submodule once while excluding its content from line estimates. Reconcile staged and working-tree identities for Git-reported moves, including intent-to-add destinations, with either inferred or provided lines. A complete rewrite can hide a staged rename in the net diff. Keep the rename and count a reused old name separately, even when the new entry exceeds the scan budget. Let Git match link identities without following the targets. Compare staged and working-tree additions plus deletions against the same baseline and use the larger total. Give incomplete Git measurements at least Standard review.
- Let Git apply rename detection and binary attributes through a disposable index and object directory. Disable diff's index refresh. Create the private empty blob before intent-to-add so Git leaves the original loose objects' timestamps intact. Keep rename limits independent of local display settings and disclose incomplete comparisons.
- Pair Git's raw modes with the line counts in each comparison. Count additions to a regular file and deletions from a regular file independently. Keep link and submodule text out of estimates. Include bounded replacements after staged deletions in the working-tree comparison. Treat conflicts and these replacements as incomplete.
- Count each live destination once. Add staged changes and deletions without a matching destination. Join moves by index name, including swaps and returns. Keep replacements at original and intermediate names distinct. Discard superseded matches and abandoned intent-to-add placeholders.
- Reserve index-to-disk moves before matching the net diff. When occupied names hide moves, compare each affected index entry with the live Git blob IDs and file types in a separate index without an alternate. Include staged additions and tracked edits. Reassign a same-name edit only when the whole chain has distinct destinations. Share the scan and time budgets.
- Keep explicit plans independent of Git. Never open listed paths. When the list has no line estimate, size from the list and task terms, return the compatibility value zero and set `estimate_complete` false. An explicit zero is a valid estimate. Keep reasons aligned with the winning threshold or whole task term.
- Reserve quality, security, UAT, shipping and marketing receipts for their engines. Manual receipts cover planning, research and custom stages.
- Expose revalidation and review scope within the existing UAT and shipping tools. Keep source export opt-in across all transports.
- Resolve repository and data paths through `common.py`. Use the repository root and revision together when reading receipts.
- Keep `atomic_write_text` on a single filesystem. The caller may supply a temporary directory. Never copy over a live record when a rename fails.
- Use the installed runtime's host path to select default state for Antigravity, Claude and Cursor. Explicit data paths and host-provided environment variables take precedence across launchers.
- Preserve each host's event-specific output shape. Only consume pending context on a delivery path.
- Store the entire scrubbed handoff. A consuming read reserves a write transaction before selecting the newest pending note by time and ID in the current repository. Prepare the reply and any saved result before committing. Previews remain read-only. Antigravity and Claude SessionStart show up to 4,000 handoff characters and include a retrieval ID when shortened. Keep combined session context within 4,600 characters.
- Context alerts use measured input and cache counts from the final 64 KiB of the transcript. A lower bound can trigger an alert. Only a complete reading can lower the alert level or rearm it. Keep the follow-up invocation path free of transcript and database work.
- In `result_pages.py`, give each over-budget tool result a private, unique file. Keep previews and pages within 5,800 formatted JSON characters before transport framing. Preserve engine failure statuses and flag truncated custom statuses. Keep release-note previews distinct from complete Markdown. Cursor positions follow the last item actually shown. Retrieve ordered chunks through `anvil_state` with `action=result_read` and the opaque `result_id` in the active profile.
- In `state_setup.py`, give SQLite journal and idempotent schema initialization one five-second deadline for transient lock contention. Never replay a user write to recover from a lock. Return SQLite errors as structured tool failures across the CLI and both MCP transports.
- Support legacy MCP initialization and per-request discovery on the same endpoint. Validate the request version and mirrored HTTP metadata before dispatch. Keep notifications free of JSON-RPC replies.
- Keep solution searches across the selected data directory. Use `solution_notes.py` to reserve a new path for each save and preserve word boundaries in quoted searches. Roll back the new file if storing its row fails.
- Count the entire open feedback queue by repository. Show up to five entries in status and page lists by descending ID with an exclusive `before_id`. Preserve the status filter on subsequent requests.

## Work Guidance
Exercise state transitions across real process boundaries with isolated data directories.

## Verification
Run the MCP and hook tests in `tests/`, then the complete suite.

## Child DOX Index
- `engines/AGENTS.md` owns analysis and evidence decisions. This file retains transport and persistence.
