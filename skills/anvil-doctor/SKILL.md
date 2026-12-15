---
name: anvil-doctor
description: >-
  Check the installed or extracted Anvil edition, including its manifests, CLI, local MCP and hooks where
  shipped, and the health of retained SQLite state.
---

# Anvil Doctor & Upgrade Diagnostics

Use this skill to verify a fresh install, troubleshoot hooks/MCP connectivity, audit available Tier 1 CLIs, or verify an upgrade.

## Steps
1. Run `anvil_doctor` or the edition's `./bin/anvil doctor`. To check an installation, use `./scripts/install.sh --doctor-only --target <host>` or `.\scripts\install.ps1 -Action doctor -Target <host>` on Windows. A missing installation fails.
2. Confirm `plugin_root` and `distribution`. The running Anvil bundle determines both, regardless of the working directory. Editions are `full`, `claude-plugin`, `claude-desktop`, `chatgpt-plugin`, and `codex-mcp-plugin`.
3. Read the checks in the JSON report.
   - For installed Antigravity, Claude and Cursor copies, confirm `host` and `data_dir` match the intended target.
   - `invariants` checks required files and manifests for that edition.
   - `minimal_path` checks the packaged CLI with a minimal search path.
   - `mcp_handshake` checks initialization, the eight tools, ping, and a clean exit in editions that ship local MCP.
   - `hooks_contract` checks the selected Antigravity, Claude or Cursor event responses.
   - `sqlite_health` checks the retained database separately. MCP and hook probes use disposable state and leave pending handoffs intact.
   - `tier1_cli_present`, `tier1_cli_missing`, and `local_skills_advisory` describe the local environment.
4. For a check marked `skipped`, read the reason in `detail`. If a required check fails, fix the reported cause and rerun doctor. Check host installation and discovery separately.
