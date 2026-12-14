---
name: anvil-ue
description: >-
  Cross-cutting Ultimate Expression goal driver: manage GOAL.md across sessions, prove v1.0 criteria with fresh
  evidence, run evidence-backed v1.x review rounds, and converge cleanly after 3 consecutive empty rounds.
---

# Anvil Ultimate Expression (`GOAL.md`) Loop

Pairs seamlessly with Anvil's `SessionStart` and `Stop` hooks to drive multi-session builds without premature stops, false completion, or endless competitor parity.

## Commands & Flow
1. **Start (`v1.0`):**
   - Run `anvil-research` + `anvil-plan` to populate `GOAL.md` (`<!-- ue:goal v1 -->`) with a real Market Map (best of existing products, combination nobody offers, open ground) and 3–8 checkable v1.0 criteria.
2. **Build & Verify:**
   - Execute vertical slices through `anvil-build` → `anvil-review` → `anvil-uat` → `anvil-ship` → `anvil-market`.
   - Only check off a criterion in `GOAL.md` after attaching fresh command/receipt evidence.
3. **Audit Before Declaring `v1.0` Proven:**
   - Verify `anvil_state(action="status")` shows fresh `HEAD`-pinned receipts and re-run checks fresh.
4. **Evidence-Driven Review Rounds (`v1.1`, `v1.2`, …):**
   - Inputs: live operating evidence + `anvil_state(action="feedback_list")` + fresh market scan.
   - An idea passes **only** if backed by evidence fixing a real gap, strengthening the unique combination, or addressing an emerging unmet need (never blind feature parity).
   - If no new operating evidence exists yet, set `Phase: waiting-evidence` and `Next review: <YYYY-MM-DD> — needs: <evidence>` instead of rubber-stamping.
   - Three consecutive empty review rounds set `Status: achieved` and `Phase: ue-achieved`.
