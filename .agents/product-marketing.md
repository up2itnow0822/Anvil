# Product Marketing Spine: Anvil

- **Version:** `1.2.0`
- **ICP:** Staff/principal engineers, AI-native founders, and product builders using Antigravity, Claude Code, Cursor, or Codex who want production-grade, secure, concise, easily upgradable software without mega-plugin token bloat.
- **One-Line Positioning:** One zero-dependency engineering plugin covering Research through Maintain with deterministic code-quality, OWASP security, black-box UAT, clean-room shipping, and code-truth marketing gates.
- **Differentiation:** Combines Boy-Scout diff-ratcheted code maintainability, mechanically evidence-enforced black-box UAT ledgers, OWASP 2025/Agentic static + hook defenses, clean-room 1-click install/upgrade verification, and code-truth GTM claim verification inside a `<3.5 KB` always-on footprint using pure Python 3.9+ stdlib.

## Verified Claims Ledger
- Zero third-party Python dependencies; runs under both Python 3.14 and macOS system `/usr/bin/python3` 3.9.6 — source: `server/` + `tests/`
- Always-on `rules/AGENTS.md` strictly `<= 80` lines and `<= 3,500` bytes — source: `server/engines/doctor.py`
- Single stdio NDJSON MCP server exposing 8 tools (3 eager, 5 lazy, zero `variables`) — source: `mcp_config.json`, `server/mcp_server.py`
- Cross-platform single-repo packaging for Antigravity, Claude Code, Cursor, Codex, and Windows — source: `.antigravity-plugin/plugin.json`, `.claude-plugin/plugin.json`, `.cursor-plugin/plugin.json`, `scripts/install.sh`, `scripts/install.ps1`

## Analytics & Telemetry Events
*(Local-only plugin: zero external telemetry by design; local diagnostics stay in `$PLUGIN_DATA/state.sqlite`.)*

## Launch Channels & Distribution
- Local 1-command install: `./scripts/install.sh --install --doctor`
- Antigravity Plugin UI: manage live via Customizations page after install.
