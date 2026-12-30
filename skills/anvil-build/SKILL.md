---
name: anvil-build
description: >-
  Stage 3 Build: implement vertical slices cleanly with single-threaded writes (or disjoint git worktrees),
  real-implementation tests, 4-phase root-cause debugging, and Verify-Then-Simplify refactoring.
---

# Anvil Stage 3: Build, Debug & Simplify

Use this skill while implementing code, writing real-implementation tests, or debugging failures.

## Build Discipline
1. **Read Before Edit:** Inspect the DOX `AGENTS.md` chain (via `anvil_map`) and existing module contracts before editing.
2. **Single-Threaded Writes (or Disjoint Worktrees):** Never let parallel agents edit the same files concurrently. Only fan out parallel builders when each operates in an isolated git worktree on disjoint modules.
3. **Vertical Slices + Zero-Mocks Default:** Implement each vertical slice end-to-end and prove it with real tests (real temp git repos, real SQLite, real local HTTP servers, real subprocesses). Avoid net-new mocks unless the project explicitly opts in via `.anvil.json` `"allowMocks": true`.
4. **Pre-Flight Security Sink Guard:** `PreToolUse` blocks net-new `critical`/`high` Tier 0 OWASP security sinks (XSS, SQLi, CMDi, dynamic `eval`, unsafe deserialization) and agentic prompt-poisoning directives during edits using a Boy-Scout net-new count ratchet; touching legacy files without adding sinks still passes, and projects can opt out via `.anvil.json` `"allowSecuritySinksOnEdit": true`.
5. **Verify-Then-Simplify Pass:** Immediately after tests go green, run `anvil_quality(scope="diff")` and `anvil_security`. Refactor any complexity, nesting, duplication, dead-code, or silent-failure findings while re-running tests to prove behavioral equivalence.
6. **Update DOX Contracts:** If you added modules, changed interfaces, or altered invariants, update the nearest owning `AGENTS.md`.

## 4-Phase Systematic Root-Cause Debugging (Mandatory on Failures)
Triggered automatically if Anvil's **3-Strike Doom-Loop Breaker** fires:
1. **Reproduce deterministically** with the smallest real command/input; capture exact error output.
2. **Isolate the root cause** by inspecting actual state/data flow—never guess-patch symptoms.
3. **Form and test one falsifiable hypothesis** at a time.
4. **Fix the root cause and add a regression test.** Save the lesson from a non-trivial fix with `anvil_state(action="solution_add", title="<issue>", body="<cause, fix and verification>")`.
