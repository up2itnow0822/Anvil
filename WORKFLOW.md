# Workflow: Verify release claims and packaged instructions
**Status:** running

## v1.7 verification
- [x] Reproduced eight failures with installed 1.6.0. Compared actual CLI exits with documentation findings, opened each edition and exercised the host commands. A different model reviewed all proposals and confirmed the test catalog had hidden a gap in the delivered ZIP.
- [x] All six documentation trials passed on the development build. Confirmed complete option and event names, version suffixes, valid and missing links, metadata on page twelve and pending evidence for benchmarks and installs.
- [x] The five archive checks passed. Claude Code 2.1.352 installed from both the checkout and its ZIP in separate profiles. Codex 0.164.0 used the catalog supplied in its ZIP. Both offline hosts passed discovery and removal.
- [x] Two reviewers reproduced incorrect results for list fences, indented examples, digit-leading options and JavaScript regular expressions. A second review found that nested quotes and HTML examples triggered false warnings and an inline comment could hide a later link. Corrected the parser and verified the surrounding prose. All 28 market tests passed on both Python versions.
- [ ] Verify both interpreters, the reviewed tree, an approved merge, main checks and the upgraded installation.

## v1.6 verification
- [x] Reproduce ten failures through installed 1.5.0 with disposable profiles. Confirm repeat initialization, concurrent records, handoff delivery and incomplete actions with separate model reviews and test them against the previous release.
- [x] Twelve simultaneous writes left all 12 records across two profiles, and all 12 same-name captures preserved distinct outputs. Verified recovery after terminating a writer on POSIX. Follow-up tests cover pre-fix captures, inconsistent timestamps, unreadable files and committed retry history.
- [x] Verified single-consumer delivery, two SessionStart adapters, complete recovery of a long note and retry after a failed result write.
- [x] Compared all nine required actions in CLI help and packaged discovery. The official client tested missing and blank fields over both transports.
- [x] A follow-up review caught relative path spellings and an interrupted atomic save. Four paths survived a records-only commit. The original ledger stayed byte-identical after a terminated write and revalidation passed after retry.
- [x] Retested parent path segments and case aliases with both current and legacy checks. A clean records-only commit retained its passing result.
- [x] Both model critiques covered the final tree, both Python suites ran 243 tests and the two filesystem skips ran on Linux. All five checksums and both host installs passed. [PR #12](https://github.com/up2itnow0822/Anvil/pull/12) merged that tree and all eight main jobs passed. The primary upgrade retained earlier state and all ten retests passed.

## v1.5 verification
- [x] Reproduce incomplete maps, remote report loss and simultaneous first-use failures in the installed version. Check the same cases independently with another model.
- [x] Matched all 15 Lean and two native C paths to a release inventory. A second model found three ambiguous import cases and a CommonJS directory index. The corrected links agree with TypeScript, Python and Node. Tests cover static path resolution and focused ranks.
- [x] The installed client recovered all 50 subjects over HTTP after a restart. Every official client mode retrieved a complete 64-file map on both transports. Checked page size, malformed requests, custom statuses and profile boundaries.
- [x] All 40 simultaneous and eight sequential request pairs retained both receipts after the startup fix. A separate cold and warm test retained 48 receipts and 48 handoffs, each once. A persistent lock failed in 5.05 seconds. Retry after release preserved the existing rows.
- [x] A different model accepted the corrected implementation. Both real host installers and five package checksums passed. An upgrade from 1.4.0 retained state. Fourteen packaged analyzer tests passed on each local runtime.
- [x] [PR #11](https://github.com/up2itnow0822/Anvil/pull/11) merged the reviewed tree. All eight main jobs succeeded. The primary installation preserved its existing records and passed all six installed retests.

## v1.4 verification
- [x] Reproduce nine failures with installed 1.3.0. Record the original transcripts outside the product. Exercise a healthy handoff across CLI and MCP restarts.
- [x] Obtain independent model critiques of release behavior and maintenance workflows. Confirm both against working Git projects and SQLite.
- [x] Follow up on the independent review with real npm, all-skipped and mixed suites, POSIX workers, Unicode-heavy report previews and CLI options. Earlier integration checks identified a missing helper import during editing. The launcher and full quality check now pass.
- [x] The installed candidate repeated all nine failing cases successfully. Both real host installs, five package checksums, two sets of 14 analyzer checks and the isolated 1.3.0 upgrade passed. A second model reran 31 focused tests per interpreter and the timed worker control on the frozen implementation.
- [x] Both local suites, the reviewed merge and all eight [main jobs](https://github.com/up2itnow0822/Anvil/actions/runs/51089832309) passed. The primary installation preserved its existing records and passed each release and maintenance trial.

## v1.3 verification
- [x] Reproduce the missing diagnostics and hook failures using installed Anvil 1.2.0.
- [x] Verify batch processing, failed runs, project file preservation and measured alerts with fresh fixtures. Real hook calls covered a second threshold crossing, partial readings and large tool output.
- [x] Reproduce stale declarations and missing checks in composite solutions. The compiler's dry run now flags a necessary rebuild. The ordinary project build confirmed the type error. The 14 real-tool tests passed on TypeScript 5.9, 6.0 and 7.1.
- [x] Verify Git baseline reads on macOS. The separate-name test passed on Linux along with the other 13 quality tests.
- [x] Repeat independent engineering review. The reviewer confirmed that stale declarations now fail the receipt, a fresh build passes and the check preserves outputs.
- [x] Both runtime suites completed. The real host and packaged checks passed. [PR #9](https://github.com/up2itnow0822/Anvil/pull/9) and the main workflow passed. The upgraded installation repeated all 14 analyzer checks on both runtimes and preserved existing records.

## Reproducible release evidence

The candidate workflow keeps the product revision, check recording revision and release commit distinct. Use the [release guide](docs/release-evidence.md) to reproduce the handoff. The [goal](GOAL.md) tracks version acceptance and operating reviews.

## v1.2 verification
- [x] Reproduce the tracked-log change in a clean KYA checkout and verify the same 12 journeys and 27 requirements without rewriting it.
- [x] Compare Git object IDs and ZIP contents. Check omitted and transformed entries, a missing Git revision and both MCP transports.
- [x] Verify a clean-room upgrade and its retained state. The installed CLI and eight-tool MCP server passed doctor. Both local host tests passed offline.
- [x] Repeat independent engineering review after correcting committed requirement coverage, branch-specific receipts and archive naming. See the [goal record](GOAL.md#work-log).
- [x] Pass 127 tests on each of Python 3.9.6 and 3.14.10, including five extracted editions. Validate all five distribution checksums.
- [x] Confirm [PR #8](https://github.com/up2itnow0822/Anvil/pull/8), seven successful main jobs and the upgraded primary installation. External assessment belongs to the release owner.

## Original v1.0 workflow
**Status:** complete
**Objective:** Build, install live, dogfood, and adversarially UAT-verify `anvil` — a zero-bloat Antigravity-first (cross-platform portable) 7-stage engineering plugin with 8 deterministic MCP/CLI tools and lifecycle hooks.

## Phases
### Phase 1: Parallel Discovery & Deep Research (Online + Internal) — done
- [x] Track 1 (Online): Agent Workflow Plugins (`superpowers`, `gstack`, `compound-engineering`, `BMAD`, `GSD`, `spec-kit`, Anthropic official) — result: `docs/research-synthesis.md`
- [x] Track 2 (Online): Harness Engineering, Benchmarks & Code Quality (`arXiv:2602.11988`, GitClear 2026, DeepMind/MIT `arXiv:2512.08296`, Hashline) — result: `docs/research-synthesis.md`
- [x] Track 3 (Online): Security Hardening (OWASP 2025/2026 Agentic, Trail of Bits `fp-check`) & Black-Box UAT — result: `docs/research-synthesis.md`
- [x] Track 4 (Online): Neglected Stages (Research, 1-Click Ship, Market/GTM Sync, Maintain/GC) — result: `docs/research-synthesis.md`
- [x] Track 5 (Internal): Local Audit (`claude-meta`, `claude-plugins-official`, 3,785-entry Claude cache, 46 hidden `synced/` skills, Antigravity Marketplace) — result: `docs/research-synthesis.md`
- [x] Track 6 (Online + Internal): Antigravity Native Specs (`agy 1.5.19`, minimal-PATH trap, NDJSON MCP, protojson hooks, cross-platform manifests) — result: `docs/research-synthesis.md`

### Phase 2: Adversarial Verification & Conflict Resolution — done
- [x] Verifier V1: Refuted 9 cross-track conflicts and locked 10 anti-bloat invariants — result: `docs/research-synthesis.md`

### Phase 3: Modular Core Implementation — done
- [x] Core foundation: `server/common.py`, `server/state_db.py`, `server/engines/shell_guard.py`, `server/engines/shell_git.py`, `server/engines/edit_guard.py`, `server/hook_engine.py` — result: 0/0/0 self-quality & security
- [x] Deterministic analysis & lifecycle engines: `repo_map.py`, `quality.py`, `quality_ast.py`, `security.py`, `security_ast.py`, `uat_ledger.py`, `ship_engine.py`, `market_audit.py`, `doctor.py` — result: 0/0/0 self-quality & security
- [x] Entrypoints & shims: `server/mcp_server.py`, `server/cli.py`, `bin/anvil`, `scripts/*.sh`, `scripts/*.cmd`, `scripts/install.sh`, `scripts/install.ps1` — result: verified under `env -i` minimal-PATH (`6 ms` `PreInvocation`)
- [x] Plugin manifests, `<3.5 KB` `rules/AGENTS.md`, SVG logo, 11 skills, 3 Antigravity critics, and Claude/Cursor platform adapters — result: `agy plugin validate` + `claude plugin validate` green

### Phase 4: Zero-Mock Testing, Live Install, Full-Lifecycle UAT & Adversarial Audit — done
- [x] Automated zero-mock test suite (`20/20`) passing on Python 3.14.6 (`-W error::ResourceWarning`) AND `/usr/bin/python3` 3.9.6 — result: `tests/`
- [x] Independent Adversarial Auditor (conversation `96ae58df`) surfaced 11 real defects; all 11 fixed and locked with regression tests — result: `GOAL.md` Review log
- [x] Live Antigravity install (`~/.gemini/config/plugins/anvil`) + `lsrpc GetAllPlugins` + `agy plugin list` + `anvil doctor` PASS — result: `uat/UAT-LOG.md`
- [x] Full 7-stage standalone product UAT + 7/7 `REQ-001`..`REQ-007` UAT ledger + clean-tree `ship preflight` (6/6 PASS) — result: `uat/UAT-LOG.md`

## Verified Findings
- No single existing plugin covers all 7 stages with deterministic quality/security/UAT/GTM gates; `anvil` unifies the best proven patterns in a `<2.4 KB` always-on rule footprint with 8 pure Python 3.9+ stdlib tools.
- All 11 adversarial audit findings were resolved and verified: PascalCase `call_mcp_tool`, shell exfil/subshell/rm/git guards, `2>&1` non-false-positive, full live-plugin self-protection, `--upgrade --doctor`, Windows valid JSON rewrite, Cursor bare shell payload, unified SQLite path, 0/0/0 self-quality, UAT containment & PASS-only EARS, and 6 ms `PreInvocation`.

## Rejected / Unverified
- Rejected `hash_edit` MCP tool (collides with native `edit_file`).
- Rejected 18-file `.lifecycle/` sprawl (replaced by repo anchors + SQLite WAL/FTS5).
- Rejected WireMock/DTU mocks-by-default (violates zero-mocks invariant).
- Rejected installing `Superpowers` or `gstack` alongside `anvil` (skill/hook/state collision).

## Blockers
*(none)*
