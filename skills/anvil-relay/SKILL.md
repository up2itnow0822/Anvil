---
name: anvil-relay
description: >-
  Cross-cutting peak-quality Context Relay: save secret-scrubbed session handoffs before context rot hits
  and resume cleanly in fresh sessions with exact state, HEAD receipts, and next steps.
---

# Anvil Context Relay (Handoff & Resume)

Anvil's `PreInvocation` hook reads measured usage from the last 64 KiB of the transcript. A notice marked “at least” has an unknown cache count. A complete low reading rearms alerts. If usage is missing or outside that window, the hook stays silent. Save a handoff manually before changing sessions.

## Saving a Handoff
1. Gather exact ground truth first: run `anvil_state(action="status")` and `git status --short` + `git rev-parse --short HEAD`.
2. Compose a dense, concrete handoff (< 4,000 chars) covering:
   - **Goal & Current Stage:** version, active `GOAL.md` criteria remaining, current branch & `HEAD` SHA.
   - **Verified Done:** passing test commands and receipt digests already proven.
   - **In-Flight / Exact Next Step:** exact file paths, line numbers, and failing test or next vertical slice.
   - **Do Not Repeat:** rejected approaches or subtle gotchas discovered.
3. Call `anvil_state(action="handoff_save", content="<handoff markdown>")`. Anvil automatically scrubs high-confidence secrets before writing to `$PLUGIN_DATA/state.sqlite`.

## Resuming in a Fresh Session
- Anvil's `SessionStart` hook automatically injects the latest unconsumed handoff for the repository once.
- To inspect or load manually at any time, call `anvil_state(action="handoff_load", consume=false)`.
