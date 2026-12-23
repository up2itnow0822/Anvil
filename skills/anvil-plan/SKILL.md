---
name: anvil-plan
description: >-
  Stage 2 Plan: lock in Adaptive Ceremony Sizing, EARS testable requirements (REQ-*),
  STRIDE threat model, modular file boundaries, and checkable done criteria before writing code.
---

# Anvil Stage 2: Plan & Specification

Use this skill after `anvil-research` (or directly for well-understood `Standard` features) to prevent rework, spec drift, and oversized files.

## Steps
1. **Confirm Track (`Tiny` / `Standard` / `Full`):**
   - Read `reasons` from `anvil_state(action="classify", task="<change>")`. The larger of staged and working-tree totals determines the line count. A replacement counts as a deletion and an addition.
   - If `estimate_complete` is false, check the reason and supply the planned `files` and `estimated_loc`. Use zero only when you expect no line changes. Recheck the actual changes before review by omitting both inputs.
   - `Tiny`: No spec file; state the 1-line plan and move straight to `anvil-build`.
   - `Standard`: Concise implementation plan + acceptance criteria in chat or `GOAL.md`.
   - `Full`: Create/update `GOAL.md` (Ultimate Expression v1.0 criteria) AND concise `SPEC.md` with EARS-style requirement IDs (`REQ-001`, `REQ-002`, ...) so `anvil_uat(action="verify_ears")` can mechanically verify 100% traceability.
2. **Design for Conciseness, Modifiability & Easy Upgrades:**
   - Partition into cohesive modules (`<= 450` LOC per new file, function `<= 75` LOC, complexity `<= 12`, nesting `<= 4`, zero circular imports).
   - Define explicit public interfaces, SemVer/migration boundaries, and zero-downtime upgrade/rollback steps whenever touching schemas, CLIs, or APIs.
3. **Threat Model & Abuse Cases (Mini-STRIDE):**
   - Identify every untrusted input boundary (HTTP, CLI args, file paths, env vars, third-party packages, LLM prompts/MCP tools) and the exact deterministic defense (input validation, parameterized queries, `shell=False`, `realpath` checks, secret hygiene).
4. **Observability & Analytics as Spec:**
   - Define health checks and list each expected event in `.agents/product-marketing.md`. Use `` - event: `Export finished` `` for a name with spaces. Plan a separate delivery test for each event. `anvil_market` only looks for literal names in source.
5. **Handoff to Stage 3 (`anvil-build`):**
   - Record a `plan` receipt via `anvil_state(action="record_receipt", stage="plan", status="pass", summary="...")`.
   - Break work into crisp vertical slices (each slice independently testable end-to-end).
