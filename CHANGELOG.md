# Changelog

All notable changes to `anvil` are documented in this file.

## [1.8.0] - 2026-12-23
### Changed
- `state classify` measures changed Git paths and added and deleted lines. It reports the reason for a track and flags incomplete estimates. Explicit file lists and zero estimates still work for plans.
- The packaged CLI now checks Anvil itself in CI with locked Ruff, Pyright, Biome and ESLint. The job also checks compatibility with Python 3.9.

### Fixed
- A copy edit mentioning “author”, “launcher” or “capitalization” no longer triggers a larger track through a partial word match.
- Full installations leave built archives and analyzer dependencies in the checkout.
- A parent directory named `dist` no longer causes packages to lose their runtime and skills. The builder checks required components and imports the packaged runtime before replacing prior output.
- The builder runs each edition’s doctor and rejects silent native launchers. Shell scripts retain Unix line endings on Windows checkouts and executable permissions in ZIPs.
- An obstructed destination can no longer leave a mixture of old and new archives. A failed replacement restores prior outputs or reports where to recover them.

## [1.7.0] - 2026-12-23
### Changed
- Each archive includes setup and removal instructions for its edition. The Codex ZIP includes its own local marketplace. Register the extracted directory and install `anvil@anvil-local`.
- `market init` leaves untested claims pending. The audit reports how many HTML pages it checked and identifies claims that need separate runtime or benchmark evidence.

### Fixed
- The audit compares complete mixed-case and Unicode options, quoted event names, and English or Spanish version labels including prerelease and build suffixes.
- Relative Markdown links with titles, parentheses and encoded spaces now resolve correctly. Link examples inside inline code or fenced blocks are ignored.
- Static HTML checks include pages beyond the first ten and distinguish head metadata from comments and body content.

## [1.6.0] - 2026-12-23
### Changed
- CLI help and MCP discovery show required inputs for each UAT and state action. Missing and blank required values produce an error before writing. Give manual receipts an explicit stage, feedback a title and saved solutions both a title and a body.
- `uat init` resumes an existing run. Conflicting metadata or damaged records leave the original ledger intact. See [release evidence](README.md#release-evidence) for fresh runs.

### Fixed
- Concurrent callers in one checkout keep separate captures and preserve each recorded check or fix, including across different data directories.
- CLI and HTTP captures that started before a fix can no longer certify it. Unreadable evidence fails revalidation. Teams that commit a failed attempt alongside a passing retry can carry both forward when the committed bytes match the ledger.
- A handoff can be claimed by one consuming session. Long notes retain the full scrubbed text. Shortened SessionStart messages include a result ID. If report storage fails, the note stays pending.

## [1.5.0] - 2026-12-22
### Added
- Focused maps retain project-wide ranks and local imports. Maps include Lean modules, C files and headers, and distinguish local modules with similar names.
- Large reports include a private result ID. Use `anvil state result_read` to read complete JSON through CLI, stdio or HTTP, including after a restart.
- The eight MCP tools accept the 2026-07-28 request format alongside legacy initialization. HTTP reports that optional event streams are unavailable with status 405.

### Fixed
- Concurrent clients opening a profile for the first time now wait for temporary SQLite setup locks. Anvil retries only setup operations, leaving each user write to run once.
- Locked or unreadable SQLite state produces a structured error on the CLI and both MCP transports. Very long custom receipt statuses are flagged in the preview and preserved in the full result.

## [1.4.0] - 2026-12-22
### Fixed
- Smoke tests use the files committed at Git HEAD. An ignored local file can no longer make a broken package pass. Automatic Python smoke rejects empty and entirely skipped runs. Node projects with a tests directory now use their package script. Timed-out smoke runs preserve output and stop the POSIX process group.
- Documentation checks flag unsupported options even if they are prefixes of longer names. Generated help receives an advisory when no literal appears in source.
- Release notes include the entire Git range and explain when history is incomplete. Large reports keep distinct local files.
- Same-title decisions retain separate Markdown files. Searches find terms such as `Cargo.toml` and `React.useEffect`.
- Feedback counts include the whole queue. Use `--before-id` to read the next page.

## [1.3.0] - 2026-12-22
### Changed
- Quality checks submit all selected paths to Ruff, Biome, ESLint and Pyright. TypeScript checks project configurations and references. An incomplete run fails the receipt and retains diagnostics from earlier batches.
- Anvil disables Ruff fixes and directs incremental compiler state outside the project. The packaged CLI is tested against real analyzer binaries.
- Context alerts use token measurements, label incomplete cache totals and rearm after a complete low reading.

## [1.2.0] - 2026-12-22
### Added
- `anvil uat revalidate` checks saved evidence and records the result without rewriting the acceptance log.
- `anvil ship review_scope` identifies the committed tree and optionally exports a verified source ZIP for an independent reviewer.

### Changed
- Ship preflight rechecks requirement coverage and explicitly labels its six local gates. Independent release clearance remains a separate decision.

## [1.1.0] - 2026-12-13
### Added
- Exact transcript token and prompt-cache hit-rate telemetry in `PreInvocation` (`input_tokens + cache_read_tokens` tail-64 KB reader for Antigravity & Claude Code transcripts).
- Automatic `~/.local/bin/anvil` symlink management in `scripts/install.sh` (`--install`, `--upgrade`, `--uninstall`) for 1-word CLI access across terminals and IDEs.
- Multi-language brace-block complexity, nesting, and LOC analysis for JS/TS/Go/Rust in `server/engines/quality_ast.py`, plus JS/TS SQL template-literal, `child_process.exec`, and `req.params`/`req.query` path-traversal sinks in `server/engines/security.py`.
- Auto-detected Tier 1 CLI adapters in `server/engines/tier1_adapters.py` (`ruff`, `biome`, `eslint`, `tsc`, `pyright`, `shellcheck`, `bandit`, `semgrep`, `gitleaks`, `osv-scanner`).
- Enhanced `anvil_doctor` checks: `claude plugin validate`, SQLite WAL `PRAGMA quick_check` + row counts, and `PATH` CLI reachability.

## [1.0.0] - 2026-12-13
### Added
- Native Antigravity plugin bundle (`.antigravity-plugin/plugin.json`, root `hooks.json`, zero-`variables` `mcp_config.json`, `<3.5 KB` `rules/AGENTS.md`, SVG logo) plus isolated Claude Code, Cursor, Codex, and Windows adapters.
- Pure Python 3.9+ stdlib zero-dependency MCP stdio server + `bin/anvil` CLI mirroring 8 tools (`anvil_map`, `anvil_quality`, `anvil_security`, `anvil_uat`, `anvil_ship`, `anvil_market`, `anvil_state`, `anvil_doctor`).
- SQLite WAL + FTS5 out-of-repo state engine (`$PLUGIN_DATA/state.sqlite`) for HEAD-pinned SHA-256 stage receipts, secret-scrubbed `context-relay` handoffs, 3-strike doom-loop telemetry, `docs/solutions/` search, and Stage 6/7 → Stage 1 feedback queue.
- Deterministic lifecycle hooks (`SessionStart`, `PreInvocation`, `PreToolUse`, `PostToolUse`, `Stop`) porting Bill's 11 guardrails modules (POSIX shell tokenizer, git/merge hygiene, net-new mock blocker, high-confidence secret blocker, hook self-protection, path containment, `force_ask` one-way doors, diff-scoped verify/GOAL Stop gate).
- 11 progressive-disclosure skills spanning all 7 lifecycle stages (`Research`, `Plan`, `Build`, `Review`, `UAT`, `Ship`, `Market`, `Maintain`) plus `UE`, `Relay`, and `Doctor`, alongside 3 verified fresh-context Antigravity specialist subagents (`anvil-code-critic`, `anvil-security-auditor`, `anvil-scout`).
- Silent minimal-PATH POSIX (`/bin/sh`) and Windows (`.cmd`) launchers plus 1-command `scripts/install.sh` and `scripts/install.ps1` supporting `--install`, `--upgrade` (with live `RefreshMcpServers` RPC), `--uninstall`, `--check`, `--doctor`, and `--target`.
