---
name: anvil-ship
description: >-
  Stage 5 Ship: verify HEAD-pinned quality/security/UAT receipts, sync SemVer manifests, synthesize changelogs,
  run clean-room 1-click install+doctor smoke tests, verify rollback readiness, and gate irreversible publishes.
---

# Anvil Stage 5: Release Engineering & Clean-Room Ship

Use this skill to move a UAT-verified build cleanly to a 1-click installable, easily upgradable, rollback-safe release.

## Steps
1. **Sync versions and synthesize the changelog**
   - Call `anvil_ship(action="version_sync")` for a read-only check. Supply `version` explicitly to update the supported static declarations. Use strict SemVer. Python package metadata also requires a PEP 440-compatible value such as `1.2.3-rc.1`.
   - Supported files include the root `plugin.json` and the plugin manifests in `.antigravity-plugin`, `.claude-plugin`, `.cursor-plugin`, and `.codex-plugin`. The tool also checks `package.json`, the local entry in `.claude-plugin/marketplace.json`, `VERSION` in `server/__init__.py`, and the static declaration in `pyproject.toml` under `[project]` or a standalone `[tool.poetry]`.
   - The setter validates before writing and verifies the result from disk. It attempts to restore completed writes after a write or verification failure. Inspect the Git diff after an interruption or a reported restoration failure. Build, tag, and publish in separate steps.
   - Call `anvil_ship(action="changelog")` on full Git history. Confirm `since_sha` and `head_sha`. When `markdown_truncated` is true, read `markdown` from the local `_spilled_full_output` file. Remotely, call `anvil_state(action="result_read", result_id=…)` with the returned ID. Repeat with `offset=next_offset` until null, join the chunks in order and parse the JSON once. Edit the draft for users before updating `CHANGELOG.md`.
2. **Prove Clean-Room 1-Click Install & Run:**
   - Commit the candidate. Call `anvil_ship(action="clean_room_smoke")` with an optional `smoke_command`. Require `pass` and `source_scope="git_head"`. Match both Git IDs to `review_scope`. The temporary home and committed files exclude edits and ignored build outputs. The command can still access tools on PATH. Directory-only checks cannot prove release identity.
3. **Verify Rollback & Upgrade Path:**
   - Confirm upgrades preserve user data/settings, support non-destructive rollback or previous-version reinstall, and do not break existing schemas or CLI flags without a migration path.
4. **Run Ship Preflight Gate:**
   - Call `anvil_ship(action="preflight")` to verify clean git tree, synced SemVer, release docs (`README.md`, `LICENSE`, `CHANGELOG.md`), and fresh `HEAD`-pinned `quality`, `security`, and `uat` receipts.
   - Keep the finalized ledger and original evidence available. On a clean candidate call `anvil_uat(action="revalidate")` to refresh the receipt without rewriting the log. The dirty-tree option still requires a valid Git commit.
   - Treat all six gates as local evidence. For an independent assessment, call `anvil_ship(action="review_scope")` on the final clean commit. Check its full commit and tree against the reviewer’s report. Do not substitute a PR head, successful CI job or UAT revision.
   - Only when a portable source copy is needed, add `export_source=true` to that call. The local ZIP includes all committed files, even tracked evidence. Review contents and permissions before any external transfer. Recheck the ZIP digest at receipt. Confirm coverage, exclusions, limitations and dispositions independently.
   - For Anvil itself, run `python3 scripts/build-dist.py` in a fresh process. The builder requires valid, matching declarations in the required source manifests and checks the loaded runtime before writing the archives.
5. **Respect One-Way Doors:**
   - Local install/upgrade (`./scripts/install.sh --upgrade --doctor`) can run directly.
   - External publishing (`git push`, `gh release create`, `npm/pypi publish`, production deploy, PR merge) requires green checks + pinned `--match-head-commit` + explicit user approval for irreversible external actions.
   - Advance directly to `anvil-market` once the release candidate is built and verified.
