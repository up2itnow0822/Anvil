# Anvil v1.1 engineering review

Reviewed [51ea567](https://github.com/up2itnow0822/Anvil/commit/51ea567445409976c6ab3230671ac52be570b8b206d52a8f45f9544c88f89401) on December 13, 2026.

**Release recommendation.** Require a fresh acceptance run before relying on v1.1 preflight for a release decision. A real test project passed all six gates after its latest check had failed. The 25 tests shipped with the reviewed revision all passed on Python 3.14. The gap was in what those tests exercised.

## What is worth keeping

Anvil's strongest design choice is the shared implementation behind local commands and MCP. A CLI capture, an MCP call and a later process can use the same local evidence without a hosted account. The standard library, isolated CLI launchers and real Git, HTTP and SQLite fixtures make failures cheap to reproduce. Preserve that architecture. The highest return comes from testing transitions between stages, especially changes after a pass and upgrades from an older installation.

## Reproduced failures and repairs

P1 means data loss, an unusable install or a false release decision. P2 means a broken workflow with an available alternative. The linked tests use temporary projects and homes.

| Priority | Observed on the reviewed revision | Acceptance condition in this change |
| --- | --- | --- |
| P1 | After a new product commit and a recorded fix, finalization credited old output to the new revision. Missing or altered evidence still earned requirement credit. | [UAT tests](../tests/test_release_evidence.py) require a stable product for built-in captures, reject stale evidence and show that recapture restores a pass. |
| P1 | A clean commit containing a later failed check retained the old passing UAT receipt. An unpacked directory also passed 6/6 on the sentinel `NO_GIT_HEAD`. | [Preflight](../server/engines/ship_engine.py) requires Git state, the same finalized ledger and current evidence hashes. A commit containing only verified records still works. |
| P1 | The default installer replaced an existing executable named `anvil`. Uninstall then removed the replacement. A broken upgrade returned failure after discarding the working installation. | [Installer tests](../tests/test_installer_e2e.py) preserve unrelated files and links, reject bad staged bundles and check retained SQLite state before activation. |
| P1 | A workspace install from the source checkout copied the staging tree into itself. Codex uninstall left eleven copied skills active. | The installer excludes its own output. [Codex migration](../scripts/codex_bridge.py) preserves matching legacy copies outside discovery, links installed skills, and leaves edited copies alone. |
| P1 | A syntax error inside a new directory produced a passing diff with zero files scanned. Git also quoted paths that the line parser treated literally. | [Quality tests](../tests/test_quality_ratchet.py) exercise untracked and committed paths with spaces, Unicode and literal arrow text. |
| P2 | Claude SessionStart returned an empty object after consuming a handoff. Long handoffs lost their final instruction. | [Hook tests](../tests/test_hooks_contract.py) check the actual payload, including the tail, one-time delivery, and preservation for unsupported hosts. |
| P2 | The ChatGPT archive included a CLI that exited 1 because its launcher was missing. | [Archive tests](../tests/test_dist_packaging.py) restore recorded executable modes and run the packaged CLI in both OpenAI bundles. |

## Follow-up repairs

**P2 · Version updates reported false success.** On the reviewed revision, a fixture with `plugin.json` and a static `[project]` version in `pyproject.toml` both at 1.0.0 returned pass from `ship version_sync --set-version 1.1.0` after updating only JSON. A second read-only check failed.

The read-only check and setter now use the same [static declarations](../README.md#release-versions). The setter validates before writing, verifies from disk, and attempts to undo completed writes after a write or verification failure. Process interruption and concurrent edits can leave a partial update. Anvil's archive builder checks required manifests against the loaded runtime before writing archives. [Regression tests](../tests/test_version_sync.py) · [Archive tests](../tests/test_dist_packaging.py)

**P2 · The CLI covered fewer inputs than MCP.** The original parser rejected estimated lines and UAT journey lists. A small task with a 350-line estimate classified as Full through MCP and Tiny when the CLI omitted that input.

The CLI and MCP now use one input definition for flags, tool discovery and validation. The same checks apply over stdio and HTTP. UAT lists and HTTP options, release timeouts, manual receipts and handoff controls now have CLI equivalents. Manual receipts are limited to stages outside the built-in engines. [CLI examples](../README.md#architecture--cli) · [UAT parity tests](../tests/test_uat_parity.py) · [State parity tests](../tests/test_state_parity.py)

**P2 · Bundle diagnostics assumed a full Antigravity checkout.** The original doctor required files that other editions intentionally omit. The Codex archive's relative MCP launcher worked from its extracted root and exited 127 from an unrelated directory. The later real Codex install check confirmed host discovery from the installed cache.

Doctor now checks the edition that supplied the running command. A separate working directory no longer selects another bundle. The report marks omitted checks as `skipped` with a reason in `detail`. Temporary state protects pending handoffs and keeps probe writes away from retained SQLite, which doctor checks separately. [Edition checks](../README.md#distribution-diagnostics) · [Distribution tests](../tests/test_doctor_distributions.py) · [Codex install check](../tests/codex_install.py)

## How to verify

Run from the repository root in a disposable checkout.

```sh
python3 -W error::ResourceWarning -m unittest discover -s tests -v
./bin/anvil --cwd . quality --scope full
./bin/anvil --cwd . security
./bin/anvil --cwd . market audit
python3 scripts/build-dist.py
```

The tracked [release log](../uat/UAT-LOG.md) names a 40-character revision unavailable in this SHA-256 checkout. Its six captures are ignored by Git. That historical pass cannot be independently reconstructed from the checkout alone. Keep a private, retrievable evidence set for each future release and record the corresponding published commit. Avoid publishing raw transcripts.

The original review exercised real local processes, host-shaped events, and loopback HTTP. The later installation checks cover native Windows launcher execution and local Claude Code and Codex discovery. An actual release deployment and the accuracy of arbitrary external evidence remain unverified. [Installation coverage](../README.md#installation-checks)
