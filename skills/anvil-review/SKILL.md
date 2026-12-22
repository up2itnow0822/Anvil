---
name: anvil-review
description: >-
  Stage 4a Review: run deterministic quality and OWASP security gates plus up to 2 independent fresh-context
  specialist critics (anvil-code-critic and anvil-security-auditor) with 80+ confidence and fp-check filtering.
---

# Anvil Stage 4a: Deterministic Gate + Independent Review

Use this skill before merging PRs, finishing `Standard`/`Full` features, or running a security/code audit (replaces broken Cursor/Codex-only `review-security` and `review-bugbot` wrappers).

## Steps
1. **Run Deterministic Tools First (Zero Prose Trust):**
   - Call `anvil_quality(scope="diff")` (or `scope="full"` for audits).
   - Read `tier1_runs` for the scope and completion of each optional analyzer. Fix an incomplete run and repeat the check. If referenced declarations are missing, use the project's documented build first. Confirm any required tool marked `skipped` is available before relying on its coverage.
   - Call `anvil_security(include_tier1=true)`.
   - Fix all High/Critical deterministic findings before spending critic tokens.
2. **Launch Independent Fresh-Context Critics (Max 2–3, Never Self-Review):**
   - For `Standard` / `Full` diffs, delegate in parallel to:
     - `anvil-code-critic` — checks correctness, silent failures, conciseness/modifiability, test honesty, and DOX compliance (confidence `>= 80`, explicit LGTM allowed).
     - `anvil-security-auditor` — audits OWASP Web/API/ASVS + OWASP Agentic (`ASI01`–`ASI10`) and runs mandatory **Source → Boundary → Sink `fp-check`** exploit path verification on every High/Critical candidate.
3. **Triage & Close the Loop:**
   - Fix every verified blocking finding (`confidence >= 80` or confirmed reachable exploit).
   - Re-run tests + `anvil_quality` + `anvil_security` fresh on the final `HEAD` so both receipts are green and pinned to current `HEAD`.
   - Never fabricate nitpicks on a clean diff; accept `LGTM` + `SECURITY PASS` cleanly and advance to `anvil-uat`.
