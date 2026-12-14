---
name: anvil-doctor
description: >-
  Run full Anvil health diagnostics: validate plugin manifests and invariants, test minimal-PATH execution,
  run a live NDJSON MCP handshake, verify hook protojson contracts, inspect Tier 1 CLIs, and flag broken skills.
---

# Anvil Doctor & Upgrade Diagnostics

Use this skill to verify a fresh install, troubleshoot hooks/MCP connectivity, audit available Tier 1 CLIs, or verify an upgrade.

## Steps
1. Run `anvil_doctor` (or `./bin/anvil doctor` / `./scripts/install.sh --doctor-only`).
2. Inspect every check in the JSON report:
   - **`invariants`:** verifies `rules/AGENTS.md <= 80 lines / <= 3,500 bytes`, zero `variables` in `mcp_config.json`, `<= 3` eager tools, no root `plugin.json` collision, and `0755` permissions on scripts.
   - **`agy_validate`:** verifies `agy plugin validate --json` reports zero blocking errors/warnings and `agentPluginsSpec: false`.
   - **`minimal_path`:** verifies `scripts/run-cli.sh --version` succeeds under bare `PATH=/usr/bin:/bin`.
   - **`mcp_handshake`:** verifies live `initialize` → `tools/list` (8 tools) → `ping` → clean EOF exit `0` over strict NDJSON.
   - **`hooks_contract`:** verifies all 5 hook events return exit `0` and strict camelCase protojson (including absent-`result` resilience for `agy 1.5.19`).
   - **`tier1_cli_present` / `tier1_cli_missing`:** lists optional Tier 1 accelerators auto-merged when present.
   - **`local_skills_advisory`:** flags broken cross-IDE skill wrappers (such as legacy `review-security` / `review-bugbot`).
3. If any check fails, fix the exact reported cause and re-run `anvil_doctor` until `status == "pass"`.
