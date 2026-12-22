---
name: anvil-maintain
description: >-
  Stage 7 Maintain & Compound: capture root-cause fixes into FTS5 docs/solutions/, run background GC sweeps
  for legacy debt & DOX AGENTS.md drift, execute safe dependency/CVE upgrades, and queue findings into Stage 1.
---

# Anvil Stage 7: Maintenance, Safe Upgrades & Compounding Memory

Keep shipped products fast, secure, clean, and progressively easier to evolve over time.

## Steps
1. **Compound Institutional Knowledge (`docs/solutions/` + FTS5):**
   - After resolving any non-trivial bug, security issue, or subtle integration quirk, call `anvil_state(action="solution_add", title="...", tags=[...], body="...")`.
   - This writes a YAML-frontmattered markdown note to `docs/solutions/` AND indexes it in `$PLUGIN_DATA/state.sqlite` FTS5 so Stage 1 (`anvil-research`) surfaces it automatically in future sessions.
   - Keep the returned path. A repeated title gets a new filename. Query `solution_search` using the original spelling of identifiers such as `React.useEffect`. The index covers projects sharing the selected data directory.
2. **Codebase Garbage-Collection & DOX-Drift Sweep:**
   - Run `anvil_quality(scope="full")` and `anvil_security(include_tier1=true)` periodically.
   - Review `legacy_debt` (oversized legacy files, clones, complexity hotspots, DOX `AGENTS.md` broken paths) and either resolve high-leverage debt in a focused PR or log prioritized items via `anvil_state(action="feedback_add", source_stage="maintain", ...)`.
3. **Safe Dependency, Schema & CVE Upgrades:**
   - Check lockfiles, floating versions, and CVE advisories (`anvil_security` + detected Tier 1 `trivy`/`osv-scanner`/`npm audit`/`uv`).
   - Apply upgrades in small, isolated commits; prove behavioral equivalence by re-running unit tests, `anvil_quality`, `anvil_security`, and `anvil_ship(action="clean_room_smoke")`.
   - Maintain backward-compatible migrations and documented rollback commands whenever upgrading persisted state or public APIs.
4. **Close the Loop to Stage 1 (`anvil-ue`):**
   - Read `feedback_list` newest first. Pass the response's `next_before_id` as `before_id` until it is null. Follow `_spilled_full_output` locally for complete records. When reading a compact page, continue with that page's cursor.
   - Review queued production/maintenance evidence (`anvil_state(action="feedback_list")`) during the next `anvil-ue` review round to decide whether a v1.x release is evidence-justified.
