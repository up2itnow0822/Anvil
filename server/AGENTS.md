# Runtime

## Purpose
Expose the same engines through the CLI and MCP, and deliver lifecycle events to the correct host.

## Ownership
The runtime owns argument mapping, protocol framing, hook translation and SQLite state. The repository root defines the supported Python versions, tool count and platform rules.

## Local Contracts
- Define public tool inputs in `tool_inputs.py`. Use the same schemas for MCP discovery, CLI options and validation in `dispatch_tool`. Keep JSON-RPC stdout free of diagnostics.
- Preserve omitted values, explicit false and empty lists. Keep `data_dir` at the transport boundary. Pass child argument vectors through unchanged after the optional separator.
- Reserve quality, security, UAT, shipping and marketing receipts for their engines. Manual receipts cover planning, research and custom stages.
- Expose revalidation and review scope within the existing UAT and shipping tools. Keep source export opt-in across all transports.
- Resolve repository and data paths through `common.py`. Use the repository root and revision together when reading receipts.
- Use the installed runtime's host path to select default state for Antigravity, Claude and Cursor. Explicit data paths and host-provided environment variables take precedence across launchers.
- Preserve each host's event-specific output shape. Only consume pending context on a delivery path.
- Context alerts use measured input and cache counts from the final 64 KiB of the transcript. A lower bound can trigger an alert. Only a complete reading can lower the alert level or rearm it. Keep the follow-up invocation path free of transcript and database work.
- Give each over-budget response a private, unique file. Keep release-note previews distinct from complete Markdown. Cursor positions follow the last item actually shown.
- Keep solution searches across the selected data directory. Use `solution_notes.py` to reserve a new path for each save and preserve word boundaries in quoted searches. Roll back the new file if storing its row fails.
- Count the entire open feedback queue by repository. Show up to five entries in status and page lists by descending ID with an exclusive `before_id`. Preserve the status filter on subsequent requests.

## Work Guidance
Exercise state transitions across real process boundaries with isolated data directories.

## Verification
Run the MCP and hook tests in `tests/`, then the complete suite.

## Child DOX Index
- `engines/AGENTS.md` owns analysis and evidence decisions. This file retains transport and persistence.
