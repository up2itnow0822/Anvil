# Anvil

**Full-lifecycle engineering plugin for Antigravity, Claude Code, Cursor, and Codex.**

Version `1.8.0`

Anvil unifies all 7 product engineering stages—**Research → Plan → Build → Review & UAT → Ship → Market → Maintain**—behind a zero-dependency Python 3.9+ stdlib MCP/CLI toolbelt, fast deterministic lifecycle hooks, and strict anti-bloat invariants.

## One-Click Install & Verify

These commands run from a source checkout. If you downloaded a package, use the README inside your [extracted edition](#distribution-diagnostics). The Claude Code and Codex ZIPs each include a local marketplace.

```sh
./scripts/install.sh --install --doctor
```

Upgrade in place. With `--doctor`, the POSIX installer checks retained SQLite state and validates the staged bundle before replacing the current installation. It requests an Antigravity MCP refresh when the host supplies a session token.

```sh
./scripts/install.sh --upgrade --doctor
```

The default install links the CLI at `~/.local/bin/anvil` when that name is free. If you already have another tool there, the installer preserves it and prints the path to Anvil's own launcher.

Full installs and upgrades leave release outputs in the checkout’s `dist/` directory and optional test dependencies in `tests/analyzers/node_modules/`. Neither directory is needed to run Anvil.

Check version status or uninstall cleanly:

```sh
./scripts/install.sh --check
./scripts/install.sh --uninstall
```

Cross-platform targets (`antigravity` default, plus `workspace`, `claude`, `cursor`, `codex`):

```sh
./scripts/install.sh --install --target claude
```

The POSIX Codex target links skills into `~/.agents/skills`. Upgrade and uninstall move unchanged v1.1 copies from a recorded installation to a printed archive path outside the skills directory. Edited copies and name collisions stay in place. Check any warnings for skills that still use a local copy. This bridge does not register an MCP server.

Or in Claude Code (2.1.275+) directly from the marketplace repo:

```text
/plugin install anvil --marketplace up2itnow0822/Anvil
```

On Windows use PowerShell 7 and Python 3.9 or newer. Choose `antigravity`, `claude` or `cursor`. The installer writes native MCP and hook commands for that target. Doctor checks that the Python interpreter running the probes matches those commands. If you switch environments, set `$env:ANVIL_PYTHON` to the original interpreter or upgrade to bind the installation to a different one.

```powershell
.\scripts\install.ps1 -Action install -Target antigravity
.\scripts\install.ps1 -Action doctor -Target antigravity
```

Use `-Action upgrade` to validate a replacement before switching bundles. Ordinary uninstall retains data. The installer configures the files on disk. The host may require separate registration.

## Installation checks

The [CI workflow](.github/workflows/ci.yml) runs three installation checks and a packaged analyzer check alongside the standard test matrix. Each uses temporary profiles. The Linux host jobs verify pinned archives from GitHub Releases, then run offline without signing in or making model requests.

| Environment | Local command | What it verifies |
| --- | --- | --- |
| Native Windows with PowerShell 7 | `python tests/windows_install.py -v` | Installs all three targets in paths with spaces, exercises the installed MCP and hook commands, runs doctor and checks upgrade and uninstall. A broken upgrade must preserve the working installation. |
| Claude Code on Linux or macOS | `python3 tests/claude_install.py -v` | Registers the checkout and extracted ZIP in separate profiles. Validates both caches, runs the installed CLI and declared MCP command, then removes each plugin and marketplace. |
| Codex on Linux or macOS | `python3 tests/codex_install.py -v` | Installs the extracted ZIP through its bundled marketplace. Codex must report 11 enabled skills from its cache and all eight tools from the running MCP server before uninstall. |
| Packaged quality tools on Linux or macOS | `ANVIL_BIN=/absolute/path/to/bin/anvil python3 tests/quality_tools.py -v` | Exercises the CLI with Node, Ruff, Biome, ESLint, TypeScript and Pyright on PATH. CI uses the extracted Codex ZIP and locks in `tests/analyzers/`. It also checks the Git checkout with all four applicable analyzers and verifies Python 3.9 compatibility. |
| Official MCP client on Linux or macOS | `ANVIL_BIN=/absolute/path/to/bin/anvil node tests/analyzers/mcp-client.mjs` | Run after installing the test dependencies with `npm ci --prefix tests/analyzers --ignore-scripts`. The client retrieves a complete map over stdio and loopback HTTP in five negotiation modes. CI installs dependencies outside the checkout and disables external networking for the test. |

Set `CLAUDE_BIN` or `CODEX_BIN` to the absolute path of the matching executable if it is outside PATH. Windows coverage exercises the adapter commands directly. Desktop application registration for Antigravity and Cursor remains a separate check.

## What Makes Anvil Different

| Capability | Deterministic Mechanism |
| --- | --- |
| **Zero Context Bloat** | Always-on `rules/AGENTS.md` strictly `<= 80` lines / `<= 3,500` bytes; 11 progressive-disclosure skills; 8 coarse-grained MCP tools (3 eager, 5 lazy, zero `variables`). |
| **Adaptive 3-Track Sizing** | Auto-classifies work into `Tiny` (`<=2` files, `<=50` LOC — zero extra docs), `Standard`, or `Full` (all 7 stages). |
| **Concise, Modifiable Code** | `anvil_quality` runs Boy-Scout diff-ratcheted LOC, cyclomatic complexity, nesting, param-count, Rabin-Karp clone, import-cycle, net-new mock, and DOX `AGENTS.md` drift checks (auto-merging `ruff` when installed). |
| **Hardened Security** | `PreToolUse` shell tokenizer blocks destructive `rm`, force/main pushes, bad `gh pr merge` flags, obfuscated pipe-to-shell/exfil, hook tampering, net-new mocks, and secret leaks (`force_ask` on one-way doors). `anvil_security` audits OWASP AST sinks, prefix+entropy secrets, supply-chain pinning/slopsquatting, and OWASP Agentic MCP/skill poisoning (auto-merging `bandit`/`shellcheck`). |
| **Evidence-Enforced UAT** | `anvil_uat` mechanically refuses `PASS` checks lacking fresh, non-empty, post-fix CLI/HTTP evidence files and checks EARS `REQ-*` traceability before writing `uat/UAT-LOG.md` and a `HEAD`-pinned receipt. |
| **Clean-Room Ship & Upgrades** | `anvil_ship` verifies `HEAD`-pinned quality/security/UAT receipts, SemVer manifest parity, changelog generation, and isolated temp-dir clean-room install+doctor smoke tests. |
| **Public documentation** | `anvil_market` compares version labels, long options and event names with repository files. It checks relative links and reports missing HTML metadata. |
| **Compounding Maintenance** | Out-of-repo SQLite WAL + FTS5 store (`$PLUGIN_DATA/state.sqlite`) retains `HEAD`-pinned receipts, secret-scrubbed context-relay handoffs, 3-strike doom-loop telemetry, `docs/solutions/` search, and Stage 6/7 → Stage 1 feedback. |

## Architecture & CLI

The CLI and both MCP transports expose the same eight tools and share input validation. Run `./bin/anvil uat --help` or `./bin/anvil state --help` to see the required flags for each action. MCP clients get the same requirements from `tools/list` using conditional JSON Schema. Required text must contain a non-whitespace character. The CLI uses hyphens in flag names and MCP uses underscores in JSON field names.

```sh
./bin/anvil map
./bin/anvil quality --scope diff
./bin/anvil security
./bin/anvil uat status
./bin/anvil ship preflight
./bin/anvil market audit
./bin/anvil state classify --task "Build new API endpoint"
./bin/anvil doctor
```

Pass list items as separate arguments and JSON objects as a single quoted argument. Omit the file list to detect Git changes or pass an empty list to count zero files. Use the equals form for items that start with a dash, such as `--files=-example.py`. Use the path returned by a capture as `EVIDENCE_PATH` when recording a check.

```sh
./bin/anvil state classify --task "Update release notes" --estimated-loc 350 --files README.md CHANGELOG.md
./bin/anvil uat init --journeys install upgrade
./bin/anvil uat capture_http --url http://127.0.0.1:8000/health --headers '{"Accept":"application/json"}'
./bin/anvil uat record_check --check-id UAT-01 --evidence-path "$EVIDENCE_PATH" --outcome PASS --req-ids REQ-001 REQ-002
./bin/anvil state record_receipt --stage plan --status pass --payload '{"reviewed":true}'
```

Captures default to 30 seconds for commands and 15 seconds for HTTP. Clean-room smoke tests default to 45 seconds. Keep secrets out of command arguments and stored evidence. Manual receipts are for stages such as `plan` and `research`. The `quality`, `security`, `uat`, `ship` and `market` engines issue their own receipts.

### Choose a review track

Run `./bin/anvil state classify --task "Revise the installation guide"` to measure local Git changes. Anvil counts individual untracked files, skips ignored additions and counts a rename once. If you move a file twice and reuse its original or intermediate name, the replacement counts separately. When two moves cross, Anvil uses Git's rename records and exact file matches to avoid counting an intermediate name twice.

Anvil compares staged and working-tree changes with the same baseline, counting additions plus deletions. It uses the larger total so partial staging does not count the same edit twice. Staging everything can change the count if Git loses the intermediate moves. If a file moves into an occupied name and changes there, Git can report a deletion and an edit. Supply an explicit file list when the move is no longer visible and the contents differ.

| Track | File or line threshold |
| --- | --- |
| Tiny | At most 2 files and 50 lines |
| Standard | At least 3 files or 51 lines |
| Full | At least 8 files or 300 lines |

The highest applicable track wins. Task terms can raise it, for example “API” to Standard or “migration” to Full. Check `reasons` for the deciding factor.

For a plan, pass `--files` and `--estimated-loc`. Anvil counts the listed paths without opening them. If you give only a list, sizing uses the file count and task terms. The returned zero is a placeholder and `estimate_complete` is false. An explicit `--estimated-loc 0` counts as an estimate.

Anvil uses a temporary Git index to recognize moves made in an editor without staging your changes. It includes up to 1,024 new files totaling at most 8 MiB. When a regular file replaces a symbolic link or vice versa, Anvil counts the regular file’s changed lines and excludes the link target. Binary files, links, conflicts, replacements after staged deletions, large rename sets and time limits can leave a measurement incomplete. An incomplete Git scan selects at least Standard. Check `reasons` and supply both inputs if needed.

### Find the files behind a change

Run `./bin/anvil map --focus server/engines/ --max-files 5` to see the five highest-ranked matches. Anvil ranks the project before filtering, so a file keeps its rank and links to files outside the selected directory. Compare `total_source_files` (matches before the limit) with `project_source_files` (the full inventory).

The map shows up to eight symbols and six local imports per file. It recognizes Python packages, relative JavaScript and TypeScript paths, Lean modules and quoted C includes. It skips Lake's `.lake` cache. Check the compiler or project configuration for aliases, generated code and dynamic imports. Anvil reads source text without running project code.

### Read a large report remotely

When a response includes `result_id`, the preview has a saved JSON report. Keep the ID private and use the same Anvil data directory for subsequent calls. On the server you can also open the path in `_spilled_full_output` when present.

Anvil budgets 5,800 characters per formatted tool result or page. MCP sends the same result as text and structured JSON, so the full message can be larger. Token usage varies by model and content.

```sh
./bin/anvil state result_read --result-id "$RESULT_ID" --offset 0
```

Over MCP, call `anvil_state` with `action` set to `result_read` and the returned `result_id`. Start at zero and pass each `next_offset` as the next `offset` until it is null. Concatenate the decoded `chunk` strings in order, then parse the combined JSON once. A page can end inside a JSON escape. Use `total_bytes` to check the combined ASCII length.

### Connect an MCP client

Use `scripts/run-mcp.sh` for stdio or `./bin/anvil mcp-http` for the local HTTP endpoint at `http://127.0.0.1:8765/mcp`. Set `ANVIL_MCP_TOKEN` in the server environment to require a matching bearer token. Keep the endpoint on loopback and use trusted clients. Tool calls can read project files and run commands with the server user's permissions.

Anvil supports synchronous tool discovery and calls. Clients can use the legacy initialization handshake or the [2026-07-28 per-request protocol](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning). On HTTP, let the SDK mirror the request version, method and tool name in headers. A browser Origin must match the local endpoint. HTTP 405 on an authorized event-stream probe means this server uses direct responses. It offers no background stream or subscriptions.

### Check public documentation

Run `anvil market init` to create `.agents/product-marketing.md` once. Fill in the target audience, claims and evidence. Run `anvil market audit` to check that file, `README.md` and `llms.txt` against the working directory.

| What to write | What the static audit can check |
| --- | --- |
| A standalone long option in backticks, such as `--data-dir` | Exact spelling and case in scanned source, including Unicode. Generated `--help` may need a manual check. |
| A line starting with `Version` or `Versión` followed by the release number | The full identifier, including prerelease and build suffixes, against readable manifests. Use `anvil ship version_sync` for a complete release check. |
| A line like `` - event: `Export finished` `` in the marketing file | The exact quoted name in scanned source. An unrelated string with the same name can match. |
| An inline Markdown link to a repository file or directory | Local existence relative to the document, including escaped parentheses and encoded spaces. Code samples, site routes, anchors and external URLs are outside this check. |

The report includes `html_pages_checked`. Anvil looks for a nonempty title, description, Open Graph title and JSON-LD script in each eligible static HTML head. Check the structured data itself and any rendered content separately.

Anvil scans Python, JavaScript, TypeScript, shell, PowerShell, Go, Rust, JSON, Lean and C/C++ files. It skips common test, UAT and documentation directories. Parsing is best effort. Event names must appear literally in source. Escaped or assembled strings and ambiguous syntax can lead to missed matches or false positives.

Before publishing, run the documented commands against a clean install, observe event delivery in a test environment and retain reproducible benchmark results for performance claims. A passing audit alone cannot establish those outcomes.

### Check what will ship

Run `./bin/anvil ship clean_room_smoke` to test committed Git files in a temporary directory. Commit your changes first. Compare the reported commit and tree with `./bin/anvil ship review_scope`. For release notes, run `./bin/anvil ship changelog` in a checkout with full history. The [release guide](docs/release-evidence.md) explains command selection, limitations and how to open a large report.

### Save a decision and find it again

```sh
./bin/anvil state solution_add --title "Timeout policy" --body "Set the shared timeout in Cargo.toml."
./bin/anvil state solution_search --query "Cargo.toml"
./bin/anvil state feedback_list --limit 10
```

Saving another decision with the same title creates a separate file. Existing notes stay in place. Search uses the first eight terms as alternatives and respects the index's word boundaries. Solutions are searchable across projects using the same data directory. Feedback and handoffs belong to the current repository.

For the next feedback page, pass the returned `next_before_id` to `--before-id` and repeat until the value is null. Use the cursor from the response you read. The preview's cursor follows its last visible item. [Retrieve the complete report](#read-a-large-report-remotely) for any shortened items.

### Resume a session

Save the next step in the current repository. Preview it without consuming it.

```sh
./bin/anvil state handoff_save --content "Recheck the upgrade after restoring the fixture."
./bin/anvil state handoff_load --no-consume
```

By default, `handoff_load` claims the newest pending note. Concurrent readers can each claim a different note. Antigravity and Claude SessionStart can also claim one. A failed attempt to save a long response leaves the note pending. If the connection drops after Anvil prepares the response, delivery to the client is unconfirmed. Use a preview first when that matters.

SessionStart shows up to 4,000 characters of handoff text. Follow the [result ID](#read-a-large-report-remotely) in a shortened response to recover the full scrubbed note from `handoff.content` in the same data directory.

### CLI aliases

Existing spellings for version changes and command arguments remain available. Put the command flag last so child flags pass through. Use the negative switches below to skip Tier 1 security checks or allow a dirty worktree during preflight.

```text
--set-version    MCP version
--cmd-args       MCP command
--smoke-cmd      MCP smoke_command
--no-tier1       MCP include_tier1=false
--allow-dirty    MCP require_clean_git=false
```


## Reading quality results

`anvil quality` uses the Git diff by default and falls back to a full scan if no usable change set is available. Use `--scope full` for release checks. The built-in Python checks need no extra packages.

Read `tier1_runs` to see which optional tools ran. A missing tool is `skipped`. A timeout, unreadable report or failed batch is `incomplete` and fails the quality receipt. Earlier findings remain visible. A `complete` run can still report errors. The `submitted_files` count includes paths the analyzer may exclude under its own configuration.

Ruff, Biome, ESLint and Pyright receive matching paths in batches. Editing a recognized tool configuration widens that tool's selection to all matching source files. TypeScript checks discovered `tsconfig.json` projects and their references even in diff mode. Put the compiler on PATH or in the repository root's `node_modules/.bin`. Anvil disables Ruff fixes and keeps compiler state out of the checkout. When declarations for a referenced package are missing or stale, run the project's normal build and repeat quality.

Context alerts use measured input and cache counts in the final 64 KiB of the transcript. A missing measurement produces no alert. If a cache count is null, the hook can still report a lower bound. A complete reading below the threshold rearms the alert.

## Distribution diagnostics

Run `./bin/anvil doctor` from a checkout or the unpacked bundle, or call `anvil_doctor` from a running MCP server. Doctor checks the bundle that supplied the runtime. Changing the working directory leaves that bundle selection unchanged.

On macOS and Linux, extract archives with a tool that preserves Unix permissions, such as `unzip`. Python's `ZipFile.extractall` drops the executable bits needed by the CLI and hook launchers.

To build the packages, run `python3 scripts/build-dist.py` in a checkout. Verify the downloads with `(cd dist && shasum -a 256 -c SHA256SUMS.txt)`. Follow `dist/UPLOAD-GUIDE.md` for the setup and removal commands. Keep the extracted folder in place while its marketplace is registered.

The builder runs each edition’s doctor in a disposable profile and checks the shell launchers for Unix line endings. It stages all seven files, replaces the checksums last and restores prior files on replacement errors. Wait for the build to finish before reading the set. The seven replacements are separate filesystem operations.

If the builder reports a busy or interrupted release, first confirm that no other build is writing to that directory. Preserve `dist/.anvil-publish/` and its `previous/` backups. Build into a fresh directory with `python3 scripts/build-dist.py --out-dir dist/recovery` and verify its checksums before using it.

| Reported distribution | Runtime checks |
| --- | --- |
| `full` | CLI, local MCP and the selected host's hooks. A source checkout uses Antigravity hooks. |
| `claude-plugin` | CLI, local MCP and Claude hooks in the `.plugin` and `.zip` archives |
| `claude-desktop` | CLI and the MCP entry point in the `.mcpb` extension |
| `chatgpt-plugin` | CLI and the skills bundled for local inspection |
| `codex-mcp-plugin` | CLI, local MCP and the `anvil-local` marketplace in the extracted ZIP. Codex may omit the marketplace in its installed cache. |

The report marks checks for components an edition omits as `skipped` and explains why in `detail`. Missing required components fail the check. MCP and hook probes use temporary state. Doctor checks the retained SQLite database separately and leaves pending handoffs intact. See the [installation checks](#installation-checks) for host registration coverage.

To check an installed copy, use `./scripts/install.sh --doctor-only --target claude` on macOS or Linux, or `.\scripts\install.ps1 -Action doctor -Target claude` on Windows. Substitute `antigravity` or `cursor` to check those installations. A missing installation fails even when the checkout is healthy.

For these three install targets, confirm the report's `host`, `plugin_root` and `data_dir`. Doctor checks the selected host's manifest, adapters, MCP and hook commands. It exercises five Antigravity events, four Claude events or two Cursor events using the bundled launchers. During a doctor-assisted upgrade the checks run in staging, with Windows commands checked against their final paths. A failed check leaves the installed copy in place.

The installed CLI and MCP server use that host's default data directory unless you supply an override. If earlier direct launches saved data in a shared location, pass its path with `--data-dir`. The installer leaves existing databases in place. If an older installation cannot report its host, upgrade it with the current installer to run the host checks.

## Release versions

Run `./bin/anvil ship version_sync` to inspect static declarations without writing files. Pass `--set-version "$RELEASE"` to apply an explicit SemVer to the declarations. Python package metadata also requires a PEP 440-compatible value.

The command covers `plugin.json` at the root and in `.antigravity-plugin`, `.claude-plugin`, `.cursor-plugin`, and `.codex-plugin`. It also covers `package.json`, `VERSION` in `server/__init__.py`, and a static version in `pyproject.toml` under `[project]` or a standalone `[tool.poetry]`. A Claude marketplace must identify one matching plugin with a local source of `.` or `./`. Dynamic or ambiguous Python versions block the operation.

The setter validates the edit plan before writing and rereads the files before reporting success. Applying the same value again leaves the files unchanged. A write or verification failure triggers an attempt to restore the changes it made. An interruption or concurrent edit can leave a partial update. Check the reported error and Git diff before retrying. Building, tagging, and publishing are separate actions. Anvil's archive builder requires matching, valid declarations in the required source manifests and checks the loaded runtime before writing archives.

## Release evidence

Use `./bin/anvil uat init` to start or resume a run. On a retry, omit the title and journeys or supply the same values. Each capture gets its own file, even when names match. Give each check a stable ID and reuse it for retries. The ledger keeps the history and the latest result for each ID determines the count. If the ledger is busy, retry after the writer finishes. Repair or restore a damaged ledger before continuing.

For a fresh run, stop all writers and move `uat/ledger.json` and any `uat/UAT-LOG.md` into a new archive directory outside the checkout. Leave `uat/evidence/` intact. The archived records still depend on those files. The moves are separate operations. If a move fails, restore the moved file before resuming. After verifying the archive, run `init` again.

Commit the product changes before capturing passing CLI or HTTP evidence. Keep local state outside the project and ignore generated test output. If a check fails, record the fix and repeat every earlier passing check. Start new captures after recording the fix. A command or request that was already running cannot verify it.

Use `./bin/anvil uat finalize` to write the acceptance log and a local receipt. After committing release records or restoring a clean checkout, use `./bin/anvil uat revalidate` to check the saved evidence and issue a new receipt without touching the ledger or log. This checks the captured results without rerunning the original commands. Keep the original evidence bytes available, including line endings.

On the candidate commit, run quality and security again, then run `./bin/anvil ship preflight`. The six gates check local evidence. Even a 6/6 pass reports `external_clearance: not_evaluated`. Follow your project's independent release requirements separately.

### Prepare source for independent review

```sh
./bin/anvil ship review_scope
./bin/anvil ship review_scope --export-source
```

The first command identifies the clean commit, tree and tracked file counts. The second writes a verified ZIP to Anvil's data directory outside the checkout. It includes **all committed files**, including any tracked transcripts. Inspect the contents before sharing. Neither command uploads data or issues a receipt. See the [review handoff](docs/release-evidence.md) for supported files, Git attributes and how to distinguish the tested revision from the release.

## Components

- **Rules:** [rules/AGENTS.md](rules/AGENTS.md)
- **8 MCP Tools:** `anvil_map`, `anvil_quality`, `anvil_security` (eager) + `anvil_uat`, `anvil_ship`, `anvil_market`, `anvil_state`, `anvil_doctor` (lazy)
- **11 Shared Skills:** `anvil-research`, `anvil-plan`, `anvil-build`, `anvil-review`, `anvil-uat`, `anvil-ship`, `anvil-market`, `anvil-maintain`, `anvil-ue`, `anvil-relay`, `anvil-doctor`
- **3 Independent Critics:** `anvil-code-critic`, `anvil-security-auditor`, `anvil-scout`
- **Documentation:** [AGENTS.md](AGENTS.md), [CHANGELOG.md](CHANGELOG.md), [docs/research-synthesis.md](docs/research-synthesis.md), [LICENSE](LICENSE)
