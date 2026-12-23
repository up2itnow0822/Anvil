# Product Marketing Spine: Anvil

- **Version:** `1.7.0`
- **ICP:** Staff/principal engineers, AI-native founders, and product builders using Antigravity, Claude Code, Cursor, or Codex who want production-grade, secure, concise, easily upgradable software without mega-plugin token bloat.
- **One-Line Positioning:** One plugin carries a project from research to maintenance with quality checks, acceptance evidence, shipping tools and documentation checks.
- **Differentiation:** The same eight tools track regressions, connect acceptance evidence to a revision, exercise committed files and check public documentation. They run with the Python standard library.

## Verified Claims Ledger
- Public documentation checks compare complete options, event names and version labels, inspect local links and count eligible HTML pages. See `tests/test_market_claims.py` and `tests/test_market_pages.py`. A benchmark or a claim about live delivery needs a separate recorded trial.
- Claude Code and Codex can register their respective extracted ZIPs as local marketplaces. See `tests/claude_install.py` and `tests/codex_install.py`.
- Zero third-party Python dependencies; runs under both Python 3.14 and macOS system `/usr/bin/python3` 3.9.6 — source: `server/` + `tests/`
- Always-on `rules/AGENTS.md` strictly `<= 80` lines and `<= 3,500` bytes — source: `server/engines/doctor.py`
- Single stdio NDJSON MCP server exposing 8 tools (3 eager, 5 lazy, zero `variables`) — source: `mcp_config.json`, `server/mcp_server.py`
- Cross-platform single-repo packaging for Antigravity, Claude Code, Cursor, Codex, and Windows — source: `.antigravity-plugin/plugin.json`, `.claude-plugin/plugin.json`, `.cursor-plugin/plugin.json`, `scripts/install.sh`, `scripts/install.ps1`

## Analytics & Telemetry Events
*(Local-only plugin: zero external telemetry by design; local diagnostics stay in `$PLUGIN_DATA/state.sqlite`.)*

## Launch Channels & Distribution
- From a checkout, run `./scripts/install.sh --install --doctor`. From a package, use the README inside the archive.
- Antigravity Plugin UI: manage live via Customizations page after install.
