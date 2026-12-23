# Regression tests

## Purpose
Prove public behavior on real files, repositories, subprocesses, local HTTP and SQLite.

## Ownership
Tests own fixtures and assertions. CI selects the platform matrix.

## Local Contracts
Use temporary roots for mutable state. Keep the default suite runnable without optional host applications or network services.
- Check every field and action from MCP discovery against the CLI. Verify matching results and rejection before side effects with real subprocesses, loopback HTTP and SQLite.
- Exercise Git sizing on POSIX and Windows in `test_change*.py`. Cover mixed staging, editor moves, rewritten rename destinations, reused original names, intent-to-add, rename limits, binary drivers, unusual names, pre-commit changes in both object formats, explicit plans, thresholds, task terms and incomplete measurements. Compare index bytes, Git object IDs and loose-object timestamps before and after classification. Compare actual CLI and MCP results.
- Use `test_change_types.py` for links, oversized replacements and changes between links and regular files. Check both sides of the 300-line threshold. Keep a staged deletion and replacement under one filename. Exercise staged moves whose destination disappears, moves again or gets reused. Compare swaps, rotations and chains before and after staging, including intent-to-add. Cross moves with additions, identical sources in both orders, copied text, unrelated edits and abandoned placeholders.
- Keep Git fixtures, transport helpers, reusable sizing assertions and the subprocess probe for explicit path access in `change_scope_fixtures.py`.
- Verify malformed envelopes and empty version headers on the applicable transports in `test_mcp_versions.py`. Preserve silent notification handling.
- Use `test_uat_history.py` on POSIX and Windows to verify retries, malformed state, simultaneous writers across profiles, abandoned locks and recovery. Exercise captures that overlap a fix for both CLI and HTTP. Check read-only evidence on POSIX and verify historical captures against committed bytes in `test_release_evidence.py`.
- Exercise both new and legacy spellings of committed paths in `test_uat_recovery.py`. Cover case aliases and a separate same-content name on the relevant filesystems. On POSIX interrupt a real ledger write, retry it and check the working tree for leftover files.
- Exercise concurrent claims, read-only previews, complete recovery from both supported session hooks and rollback after failed storage in `test_handoff_delivery.py`.
- Exercise version changes only in disposable projects or source copies. Verify independent reads, failed edits and preservation of existing distribution files on rejection.
- Invoke `windows_install.py` directly on Windows with PowerShell 7. Run MCP and hooks from the installed target configuration with no checkout paths in the environment. Retrieve a large map by ID after upgrade on each target.
- Verify installed and staged diagnostics on Antigravity, Claude and Cursor. Check missing targets, damaged commands, recovery and co-installed data paths. Portable layout checks supplement the real Windows lifecycle.
- Install and upgrade from a prepared checkout on POSIX and Windows. Verify the source keeps its archives and test dependencies, the installed copy omits them and nested assets, lockfiles and persistent state survive.
- In `test_dist_packaging.py`, compare all output bytes from ordinary and `dist` parent paths. Remove required inputs one at a time, including Windows files on POSIX. Exercise empty modules and modules missing runtime entry points or lazily imported symbols. Check that validation preserves the previous release and recovery reproduces it.
- Run `test_dist_outputs.py` on POSIX and Windows. Check silent native launchers, shell file modes, automatic CRLF checkout and damaged line endings. Exercise obstructed output names, staging errors, a late replacement error, partial recovery, competing builds and successful retries with real files.
- Keep the seven-stage acceptance test on a disposable Git project with real CLI and loopback HTTP journeys, clean release gates and a retrievable lesson.
- Verify revalidation with fresh state on a clean records-only commit and after a failed check. Exercise SHA-1 and SHA-256 source export, including archive omissions and altered files.
- Run doctor from each extracted archive with its recorded executable permissions. Check required components, intentional skips, damage diagnostics and preservation of retained data. Include a caller inside a different checkout.
- Run `claude_install.py` and `codex_install.py` with real host binaries. Extract the unchanged release ZIPs into paths containing spaces. Use the supplied marketplaces, temporary homes and cached doctor. Verify installation and removal. Keep the checkout path covered for Claude Code. Avoid logins and model calls.
- Exercise each archive's README with its bundled market audit. Keep complete option, event and version controls in `test_market_claims.py`. Check link syntax, nested examples, comment boundaries, HTML beyond page ten and inert markup in `test_market_pages.py`.
- `quality_tools.py` exercises real analyzer binaries. The Linux job uses the test-only locks in `analyzers/`, a temporary installation outside the checkout and `ANVIL_BIN` from the extracted Codex ZIP. Test missing diagnostics, incomplete runs, recovery and project file preservation.
- Run a clean Python and JavaScript fixture with the repository's `eslint.config.mjs` and all four applicable analyzers. Introduce a misspelled identifier, require the ESLint diagnostic and verify the bytes remain unchanged.
- Exercise context thresholds across real invocations. Keep partial, missing and malformed usage records distinct from measured low counts.
- Run `test_ship_smoke.py` and `test_ship_changelog.py` against real committed trees, unavailable objects and invalid ranges. Keep a passing control for each failure mode. Exercise automatic runner selection, skipped tests, timeout output, process cleanup and CLI claims in `test_release_diagnostics.py` and the smoke tests.
- Check simultaneous solution writes and rollback, quoted FTS terms, feedback cursors and full report recovery in `test_state_parity.py` and `test_result_budget.py`.
- Compare full and focused imports across a mixed-language project in `test_repo_map.py`. Check same-name files, excluded caches and real CLI and MCP output.
- Reassemble complete reports through the transports in `test_result_pages.py`. Test fresh and warm database starts, row counts, integrity, lock release and a shared timeout across successive schema locks in `test_state_startup.py`.
- Test legacy and per-request MCP on real stdio and loopback HTTP in `test_mcp_versions.py`. Preserve direct calls without discovery and check errors before writes.
- Run `analyzers/mcp-client.mjs` beside its locked dependencies with `ANVIL_BIN` set to the packaged CLI. Check each client mode, error callbacks and complete reconstruction through the public tools. Compare discovered JSON Schema 2020-12 requirements with actual rejected calls. Keep the SDK and Ajv out of the shipped plugin.

## Work Guidance
Prove the original failure and include the corresponding successful case.

## Verification
Run `python3 -W error::ResourceWarning -m unittest discover -s tests -v` on both runtime generations specified by the root contract.
See [installation checks](../README.md#installation-checks) for the explicit platform commands. A missing host must fail its dedicated job.

## Child DOX Index
No child boundaries.
