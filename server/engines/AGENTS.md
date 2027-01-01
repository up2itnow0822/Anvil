# Engineering checks

## Purpose
Evaluate project files and return the findings used by the lifecycle tools.

## Ownership
Engines own the assessment and its supporting evidence. The parent owns dispatch and storage.

## Local Contracts
- A UAT pass requires the latest passing checks, matching evidence, and complete requirement coverage where a specification exists.
- `uat_storage.py` owns the v1 ledger shape and a bounded checkout lock across profiles. Serialize ledger reads and updates through receipt creation. Acquire the lock before selecting a UAT receipt at preflight. Never hold it while executing a captured command or request.
- Resume matching runs without edits. Refuse conflicting metadata, malformed records, inconsistent fix timestamps and an orphaned log. Keep each capture in a newly reserved file under `uat/evidence/`. Record checks and fixes without requiring write access to existing captures. Within a profile, a failed revalidation must supersede a prior pass even after damaged data is restored.
- Share evidence checks and receipts between UAT finalization and revalidation. Only finalization writes the log. Distinguish capture, recording and revalidation revisions. Recheck requirements when crediting a receipt.
- Read release requirements and test references from the committed tree through `uat_requirements.py`, including sparse checkouts. The newest receipt for the same product controls, including failed rechecks on records-only commits.
- `uat_revision.py` checks product state at both ends of a built-in capture. Hold the checkout lock during each snapshot. Compare the start time with the latest recorded fix across the ledger. Use file modification time for older and external evidence that lacks a start time.
- Only treat changed tracked captures as records when their committed bytes match the latest recorded digest for each path, including earlier failed attempts. Record the actual directory entry spelling. Match legacy aliases only when they identify the same entry. Keep distinct names separate even for hard links. Unrelated files and missing or changed blobs cannot support a pass.
- Stage ledger and log replacements outside the tracked worktree when possible. Prefer the worktree's Git directory, then an external temporary directory, then the target directory. Keep the rename atomic and never exempt unknown temporary files from product checks.
- Shipping requires a Git commit, a readable worktree, fresh stage receipts and a matching ledger digest. A commit recording UAT results must preserve the tested product and the evidence behind the receipt.
- Base review scope on one clean commit and tree. Export only on request, outside the repository. Verify paths, bytes and executable bits against Git. Neither inventory nor export issues a receipt.
- `quality_adapters.py` owns optional quality tools. Submit the entire selection in bounded batches. A configuration change can widen that tool's selection. Preserve earlier diagnostics and fail the receipt if a selected analyzer cannot complete. Keep source files and compiler outputs intact.
- Retain Git's literal path spelling for baseline reads. Match Unicode aliases only when they resolve to the same filesystem entry.
- Run TypeScript against discovered project configurations and their references. Missing declarations or a dependency flagged for rebuild by the compiler's dry run require a project build by the caller. Keep the compiler check read-only.
- Keep optional security adapters in `tier1_adapters.py`, separate from the standard-library checks. Filter `IGNORE_DIRS` paths out of gitleaks findings before applying the result cap so ignored build outputs never emit false positives or crowd out real source leaks.
- Keep `TEXT_SINK_RULES` and `scan_text_sinks` in `security_ast.py` as the single source of truth shared by `security.py` and `edit_guard.py`. In `edit_guard.py`, `check_net_new_security_sinks` enforces a Boy-Scout net-new count ratchet on `critical`/`high` Tier 0 OWASP sinks and agentic surfaces during `PreToolUse` (opt-out via `.anvil.json` `"allowSecuritySinksOnEdit": true`), skips code sinks on test paths while still checking agent surfaces, and restricts Anvil detector exemptions to Anvil's own tree.
- Use `version_sync.py` for manifest inspection, staged edits and verification. In `version_toml.py`, use the local parser on Python 3.9 and 3.10. Import `tomllib` only on Python 3.11 and later. Only edit unambiguous static declarations. Preserve unrelated content, report failed restoration and leave concurrent edits alone. Marketing can use partial evidence. Release gates require a complete scan.
- `doctor_layout.py` identifies the loaded bundle and checks its required manifests, launchers and content. Keep full, Claude plugin, Desktop MCPB, ChatGPT and Codex requirements aligned with the archive builder. Require the bundled `anvil-local` catalog for the extracted Codex edition. The configured host cache can omit it.
- The archive builder requests release validation for each expected edition. Include that edition's Windows launchers on every build host. Ordinary installed checks still use the running platform.
- Doctor runs the CLI and applicable MCP and hook probes from the bundle root with a minimal PATH and disposable state. Use known launch commands, check retained SQLite read-only and report omitted checks with `skipped` and `detail`. Preserve native Windows staging and Claude-specific hook output.
- For retained state, read live SQLite journals through SQLite. Inspect a closed database in a private temporary copy to avoid creating journal files in the installation.
- For full Antigravity, Claude and Cursor installs, `doctor_hosts.py` identifies the host from the loaded runtime's installed or staging path. Validate the selected adapter files and declared commands against installer paths. Run only that host's synthetic events from the loaded copy.
- Use `committed_source.py` for Git identities, regular tree validation and blob checks. Smoke always uses committed HEAD inside Git. Keep independent directory checks labeled. Never retry failed Git preparation as a directory check. Keep review exports restricted to clean checkouts.
- Require an exercised test for automatic Python smoke. Honor explicit commands’ own exit codes. On POSIX isolate the smoke process group and stop it on timeout.
- `market_claims.py` compares complete standalone options, literal event names and labeled product versions. Keep generated help advisory. Report unreadable inputs. Never execute the project to discover options or events.
- `market_markdown.py` resolves repository-relative inline links without a network request. Mask code examples in nested list and quote containers, literal HTML blocks and completed comments at their original offsets before checking links and claims. Only fenced Markdown examples satisfy the README quickstart check.
- `market_pages.py` inspects all eligible HTML pages for nonempty metadata in the head. Report the page count and keep example markup, comments and body content out of the result.
- `changelog.py` resolves both revisions before reading the complete range. Reject unresolved, ambiguous and incomplete Git history. Only the transport can abbreviate release notes.
- `repo_map.py` ranks files and counts dependents across the source inventory. `total_source_files` counts paths matching `focus` before the row limit. `project_source_files` counts the full inventory. Use POSIX relative paths for map rows and links. Prune `.lake` during the map walk.
- `map_sources.py` links indexed files using Lean module paths, quoted C includes, Python package paths and literal ECMAScript relative imports. Prefer explicit Python package bindings over same-named modules. Follow TypeScript extension substitution for implementation and declaration files. For extensionless JavaScript paths, check local JS files and directory indexes before source fallbacks. Skip unresolved and external references. Never run project code or build tools to build a map.
- `quality.py` applies `quality.pathOverrides` using longest-matching normalized path prefix so repositories can enforce stricter per-directory numeric budgets (such as `maxNewFileLoc`).

## Work Guidance
Use a passing control alongside each regression that rejects a release or a check.

## Verification
Run the quality, guard and UAT/ship test modules, then run the self-checks from the repository root.

## Child DOX Index
No child boundaries.
