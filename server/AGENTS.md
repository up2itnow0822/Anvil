# Runtime

## Purpose
Expose the same engines through the CLI and MCP, and deliver lifecycle events to the correct host.

## Ownership
The runtime owns argument mapping, protocol framing, hook translation and SQLite state. The repository root defines the supported Python versions, tool count and platform rules.

## Local Contracts
- Route CLI arguments through `dispatch_tool`. Keep JSON-RPC stdout free of diagnostics.
- Resolve repository and data paths through `common.py`. Use the repository root and revision together when reading receipts.
- Preserve each host's event-specific output shape. Only consume pending context on a delivery path.

## Work Guidance
Exercise state transitions across real process boundaries with isolated data directories.

## Verification
Run the MCP and hook tests in `tests/`, then the complete suite.

## Child DOX Index
- `engines/AGENTS.md` owns analysis and evidence decisions. This file retains transport and persistence.
