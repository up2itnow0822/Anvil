---
name: anvil-ship
description: >-
  Stage 5 Ship: verify HEAD-pinned quality/security/UAT receipts, sync SemVer manifests, synthesize changelogs,
  run clean-room 1-click install+doctor smoke tests, verify rollback readiness, and gate irreversible publishes.
---

# Anvil Stage 5: Release Engineering & Clean-Room Ship

Use this skill to move a UAT-verified build cleanly to a 1-click installable, easily upgradable, rollback-safe release.

## Steps
1. **Sync Versions & Synthesize Changelog:**
   - Call `anvil_ship(action="version_sync")` to confirm every manifest (`plugin.json`, `package.json`, `pyproject.toml`, `__init__.py`) matches; update static `pyproject.toml` versions separately. The setter updates supported JSON manifests and the server version. Rerun the read-only check after any bump.
   - Call `anvil_ship(action="changelog")` to generate Keep-a-Changelog entries from commits since the last tag, and update `CHANGELOG.md`.
2. **Prove Clean-Room 1-Click Install & Run:**
   - Call `anvil_ship(action="clean_room_smoke")` (optionally with explicit `smoke_command`) to copy the product into an isolated ephemeral directory + clean `HOME`, run the 1-click install + doctor/smoke check, and confirm exit `0` with zero reliance on local developer state.
3. **Verify Rollback & Upgrade Path:**
   - Confirm upgrades preserve user data/settings, support non-destructive rollback or previous-version reinstall, and do not break existing schemas or CLI flags without a migration path.
4. **Run Ship Preflight Gate:**
   - Call `anvil_ship(action="preflight")` to verify clean git tree, synced SemVer, release docs (`README.md`, `LICENSE`, `CHANGELOG.md`), and fresh `HEAD`-pinned `quality`, `security`, and `uat` receipts.
   - Keep the finalized ledger and referenced evidence available. Regenerate older receipts that lack a ledger digest. The dirty-tree option still requires a valid Git commit.
5. **Respect One-Way Doors:**
   - Local install/upgrade (`./scripts/install.sh --upgrade --doctor`) can run directly.
   - External publishing (`git push`, `gh release create`, `npm/pypi publish`, production deploy, PR merge) requires green checks + pinned `--match-head-commit` + explicit user approval for irreversible external actions.
   - Advance directly to `anvil-market` once the release candidate is built and verified.
