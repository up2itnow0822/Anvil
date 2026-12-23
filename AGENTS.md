# anvil — Repository Contract (DOX Root)

## Purpose
`anvil` is an Antigravity-first (Claude Code, Cursor, and Codex portable) full-lifecycle engineering plugin providing deterministic quality, security, UAT, shipping, code-truth marketing, and maintenance workflows via 8 zero-dependency Python 3.9+ stdlib MCP/CLI tools and fast lifecycle hooks.

## Non-Negotiable Invariants
1. **Python 3.9+ stdlib only** in `server/`: use `from __future__ import annotations`, no third-party imports, no Python 3.10+ syntax (`match`/`case`, `tomllib` without fallback). Must pass all tests under both `/usr/bin/python3` (3.9.6) and modern Python 3.14+.
2. **Always-on rule cap:** `rules/AGENTS.md` MUST stay `<= 80` lines and `<= 3,500` bytes.
3. **Tool parity and stream hygiene:** Keep the CLI and both MCP transports aligned on eight tools and one input contract. Keep 3 eager tools and 5 lazy tools with zero `variables` in `mcp_config.json`. The stdio server reserves stdout for newline-delimited JSON-RPC 2.0 and redirects diagnostics to stderr.
4. **Hook contract:** `hooks.json` stays at plugin root; every Antigravity hook exits `0` with strict camelCase protojson on `stdout` only. `PreInvocation` exits immediately when `invocationNum != 0`. `PostToolUse` treats `result` and `rootConversationId` as optional. `Stop` checks `continuationActive == false && terminationReason == "NO_TOOL_CALL" && fullyIdle == true`.
5. **Cross-platform manifest isolation:** Keep Antigravity manifest at `.antigravity-plugin/plugin.json` (no root `plugin.json`) and Antigravity native tool names in `agents/*.md`. Put Claude/Cursor agent/rule/hook adapters strictly under `platform/`.
6. **Zero-mocks tests:** All tests in `tests/` run against real git repositories, real SQLite databases, real subprocesses, and real local HTTP servers.
7. **Dogfooding:** Keep modules concise and modular (`<= 450` LOC per file where practical, clean helper functions) so `bin/anvil quality` and `bin/anvil security` stay green on this repo itself.
8. **Installation CI:** The required `build` job must fail if the POSIX matrix, native Windows installer, either real host check or the packaged quality tools job fails or is skipped. Pin the Claude Code and Codex CLI archives to official releases and SHA-256 digests. Verify before extraction. Run host and analyzer tests offline in temporary profiles without account credentials. Keep tool dependencies locked and outside the runtime.
9. **Release versions:** Use the same static version checks for shipping and distribution. A setter must verify the files on disk before reporting success. Packaging must reject missing or inconsistent Anvil declarations before touching the output directory.
10. **Distribution diagnostics:** Each of the five extracted archives must pass its own doctor checks. Keep full installer checks strict, explain intentional omissions and fail on missing required components.
11. **Release evidence:** Keep the six local gates separate from independent release clearance. A source inventory, a verified archive or an engineering critique cannot grant clearance. Use a different model to critique each improvement and verify the result with real workflows before merging.
12. **Candidate identity and history:** Smoke tests on Git use the committed tree. Release notes identify their range. Local previews must retain access to the complete result. Never overwrite a saved decision when a title is reused.
13. **Connected clients:** Keep complete results available through the same eight tools, including from a remote client with no host filesystem. Preserve handshake-based MCP alongside per-request discovery. Limit saved report reads to the selected Anvil data directory. Run the pinned official client against the packaged server on stdio and isolated loopback in the required packaged tools job.
14. **Concurrent use:** Keep action requirements consistent across discovery, help and dispatch. Preserve every acknowledged UAT write across profiles sharing a checkout. Run the acceptance history tests on native Windows as well as POSIX. A consuming handoff read may claim a note only once.
15. **Published claims:** Describe the limits of static checks in the CLI, MCP and runbooks. Keep evidence for installations, command behavior, event delivery and benchmarks separate. Each archive must include directions for that edition. Exercise Claude Code and Codex against the marketplaces shipped in their archives.
16. **Planning:** Classify actual Git changes separately from explicit plans. Explain what selected the track and whether line estimates are complete. Keep Git measurement off the hook path.
17. **Release contents:** Run each staged edition’s native diagnostics before publication. Preserve POSIX launcher line endings and executable bits across checkout platforms. Recover previous outputs on replacement errors. Keep the build independent of the checkout's parent name and omit generated releases and local analyzer dependencies from full installs.
18. **Self-checks:** Run the packaged CLI on a clean checkout offline. Require a matching revision and complete, nonempty Ruff, Pyright, Biome and ESLint runs with no findings or working-tree changes. Use the repository ESLint rules for the example client. Check the Python 3.9 target separately.

## Layout
- `.antigravity-plugin/`, `.claude-plugin/`, `.cursor-plugin/` — platform manifests
- `server/` — shared Python 3.9+ stdlib MCP server, CLI, hook engine, SQLite state DB, and `server/engines/`
- `skills/` — 11 shared progressive-disclosure `SKILL.md` runbooks
- `agents/` — 3 Antigravity native specialist critics
- `platform/` — isolated Claude Code & Cursor adapters
- `scripts/` & `bin/` — minimal-PATH POSIX/Windows shims and 1-command installer/upgrader/doctor
- `tests/` — real-repo zero-mock test suite

## Child DOX Index
The root owns product scope, release requirements, top-level manifests, CI, and the shared rules above. Read the indexed contract for each affected area before editing it.

- `server/AGENTS.md` covers CLI, MCP, hooks, and state.
- `scripts/AGENTS.md` covers installers, runtime launchers, and distribution archives.
- `tests/AGENTS.md` covers regression fixtures and release verification.
- `docs/AGENTS.md` covers research, engineering reviews, and reusable solutions.
- `uat/AGENTS.md` covers acceptance records and local evidence.
- `rules/AGENTS.md` supplies the shipped operating discipline. Its size limit applies to that file alone.
- `skills/AGENTS.md` covers shared lifecycle playbooks.
- `platform/AGENTS.md` covers host adapters. The root retains the native specialists in `agents/`.
