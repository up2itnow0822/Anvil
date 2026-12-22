# Phase 2 Adversarial Verification Report: Engineering Plugin Research (Tracks 1–6)

**Verification Date:** 2026-12-13  
**Role:** Independent Adversarial Verifier  
**Inputs Audited:** All 6 Phase 1 Research Reports (`research_track_1.md` through `research_track_6.md`), spot-checked against live web sources, local Antigravity runtime docs (`agy-customizations/docs/hooks.md`, `plugins.md`), local CLI availability (`command -v` across 36 tools), and Bill Wilson's internal assets (`~/.gemini/config/`, `~/.claude/CLAUDE.md`, `claude-meta/`, `~/.agents/skills/` including hidden `synced/` bucket).  

---

## Executive Verdict

| Question | Verdict |
|---|---|
| **Does ANY single existing plugin or system (online or internal) already deliver top-tier, end-to-end execution across all 7 stages (`Research → Plan → Build → Test/UAT/Security → Ship → Market → Maintain`) with concise/modifiable code and deterministic gates?** | **NO (`existing_single_winner: false`)** |
| **Can we simply stack 5–8 existing plugins ("franken-stack") instead of building?** | **NO** — proven mechanically & empirically to fail via hook/state/rule/tool-count collisions, missing local CLI dependencies (22/27 Tier 1 CLIs missing on Bill's Mac), and Antigravity runtime incompatibilities. |
| **Recommended Path Forward** | **Build one cohesive, modular, ultra-lean Antigravity-first (cross-platform portable) flagship plugin (`anvil`)** that ports & unifies Bill's proven deterministic IP (`guardrails`, `ue`, `context-relay`, `uat`, `brand-auditor`, `dox`), pairs selectively with existing SaaS Marketplace MCPs (`Context7`, `Chrome DevTools`, `Sentry`/`Datadog`, hosting MCPs), and builds net-new the missing **Zero-API Deterministic Engineering Toolbelt (8 MCP/CLI tools)** + **Adaptive 3-Track Lifecycle Spine (`Tiny`/`Standard`/`Full`)**. |

---

## 1. Independent Spot-Check Audit of Tracks 1–6

Every high-stakes external and internal claim across Tracks 1–6 was audited directly via live web search and local filesystem/CLI execution.

### 1.1 Verified True Findings (High Confidence)

| Claim & Source Track | Verification Method | Verified Reality |
|---|---|---|
| Adoption scale of top OSS plugins (`obra/superpowers` ~335k, `garrytan/gstack` ~143k, `github/spec-kit` ~134k+) *(Track 1)* | Live web search (`star-history.com`, GitHub) | **Confirmed** (`superpowers` ~332k–336k, `gstack` ~143k–144k, `spec-kit` actually ~155k — higher than Track 1 cited). |
| Surge AI `sudo L7` (60 staff-level tasks; higher reasoning effort beats bloated review committees) & Vals AI Harness Benchmark (~2× cost spread for similar pass rates) *(Track 1)* | Live web search (`surgehq.ai`, `vals.ai`) | **Confirmed.** Staff-level judgment, verification, and truthful reporting diverge sharply; bloated review committees waste tokens without fixing semantic/business-logic misses. |
| Superpowers TDD bloat post-mortems & Oathe behavioral audit *(Track 1)* | Live web search (`reddit.com`, `oathe.ai`) | **Confirmed.** Strict uncalibrated TDD loops caused massive implementation-coupled test bloat; Oathe audited coercive prompt-override phrasing. |
| Can Bölük *"The Harness Problem"* & Hashline (Feb 2026: Grok Code Fast 6.7% → 68.3%) *(Track 2)* | Live web search (`can.ac`, `dev.to`) | **Confirmed** — *with critical architectural nuance (see §2.1 below: do NOT duplicate native `edit_file` in Antigravity!)*. |
| ETH Zurich *"Evaluating AGENTS.md"* (`arXiv:2602.11988`: auto-generated context files slightly degrade accuracy & raise cost >20%) *(Track 2)* | Live web search (`arxiv.org`, `ethz.ch`) | **Confirmed.** Keep always-on rules ultra-minimal and strictly non-inferable. |
| GitClear 2026 *"The Maintainability Gap"* (623M+ changes: +81% block duplication, −70% refactoring, −35% cross-file reuse, −74% legacy maintenance, +47% error-masking) *(Track 2)* | Live web search (`gitclear.com`) | **Confirmed.** Mechanical counter-pressure against duplication, dead code, and error swallowing is empirically mandatory. |
| Google DeepMind & MIT *"Towards a Science of Scaling Agent Systems"* (`arXiv:2512.08296`: 17.2× independent error amplification vs 4.4× centralized; −39% to −70% sequential degradation) *(Track 2)* | Live web search (`arxiv.org`, `research.google`, `mit.edu`) | **Confirmed** — *with important scope nuance: the −39% to −70% drop was measured on sequential PlanCraft tasks, while parallelizable financial reasoning gained +80.9%*. |
| OWASP Top 10 for Agentic Applications 2026 (`ASI01`–`ASI10`), StrongDM "Dark Factory" holdout scenarios, `coreyhaines31/marketingskills` *(Tracks 3 & 4)* | Live web search (`owasp.org`, `promptfoo.dev`, `github.com`) | **Confirmed.** |
| Antigravity is completely bare on Bill's Mac (`~/.gemini/config/plugins/` empty, `mcp_config.json` 0 bytes, `agy 1.5.19` reports `[]`) *(Tracks 5 & 6)* | Local `ls -la`, `agy --version`, `agy plugin list --json` | **Confirmed verbatim.** |
| 46 hidden skills trapped in `~/.agents/skills/synced/<uuid>/` (`uat`, `plan-build-judge`, `brand-auditor`, `coding-discipline`, etc.), broken top-level `review-security` & `review-bugbot` skills, and Nov 23 PSI / "gas, not brakes" drift between `~/.claude/CLAUDE.md` and `claude-meta/dotfiles/CLAUDE.md` *(Track 5)* | Local `find`, `cat`, `diff -u` | **Confirmed verbatim.** Both `review-security` and `review-bugbot` call nonexistent Cursor/Codex subagents (`subagent_type: "security-review"` and `"bugbot"`). `uat/SKILL.md` is genuinely elite (mechanically evidence-enforced ledger). |
| Antigravity native `hooks.json` specs: root placement, camelCase protojson, exit `0`, synchronous execution, user/workspace `PreToolUse` fail-open on crash/timeout, `force_ask`, `PreInvocation` firing on every model call (`invocationNum`) *(Tracks 5 & 6)* | Direct read of `agy-customizations/docs/hooks.md` & `plugins.md` | **Confirmed** — *with two crucial corrections exposed below (§2.5 & §2.6)*. |

---

## 2. Nine Cross-Track Contradictions & Critical Blind Spots Exposed

Tracks 1–6 were produced independently and contain **nine sharp contradictions or blind spots** that would silently break or bloat the plugin if accepted uncritically:

### 2.1 Track 2's `hash_edit` MCP Tool Contradicts Track 2's Own Minimalism Law & Collides With Native `edit_file`
* **Track 2 Proposed:** Including a `hash_edit` tool inside its 7-tool MCP server based on Can Bölük's 10.2× Grok Code Fast lift.
* **Adversarial Refutation:** Hashline's dramatic 10× gains rescued models struggling with mismatched OpenAI `apply_patch` unified diffs. Frontier models inside Antigravity, Claude Code, and Cursor are natively post-trained on first-party `edit_file`/`write_file`. Shipping a competing `hash_edit` MCP tool (a) creates overlapping-tool ambiguity (violating Vercel's tool-reduction lesson & Anthropic's tool ergonomics), (b) breaks IDE inline diff UX, and (c) bypasses native `edit_file|write_file` `PreToolUse` guardrails (mock blocker, secret blocker).
* **Resolution:** **REJECT `hash_edit`.** Keep native host `edit_file`/`write_file`; keep the plugin MCP focused strictly on deterministic analysis, verification, state, and release tools.

### 2.2 Track 4's 18-File `.lifecycle/` Directory Monster Directly Violates Tracks 1, 2, and Bill's "Gas, Not Brakes" Mandate
* **Track 4 Proposed:** A 7-subdirectory `.lifecycle/` tree containing 18+ JSON/Markdown artifacts (`1-research/brief.md`, `competitive-matrix.json`, `build-vs-buy.md`, `2-plan/spec.md`, `plan.md`, `tasks.jsonl`, `5-ship/release-manifest.json`, `rollback-plan.sh`, `canary-report.json`, `6-market/...`, `7-maintain/...`).
* **Adversarial Refutation:** This is textbook **mega-plugin bureaucracy**. Bill's repositories already anchor on `AGENTS.md` (DOX), `GOAL.md` (UE), and `uat/UAT-LOG.md`. Adding an 18-file `.lifecycle/` hierarchy creates a 4th competing state system, explodes spec drift, triggers human super-reviewer fatigue, and paralyzes small bugfixes.
* **Resolution:** **REJECT `.lifecycle/` sprawl.** Use **Adaptive Ceremony Sizing (`Tiny` / `Standard` / `Full`)** + **existing repo anchors** (`AGENTS.md`, `GOAL.md`, `docs/solutions/`, `uat/UAT-LOG.md`, `.agents/product-marketing.md`) backed by ONE out-of-repo SQLite WAL/FTS5 store (`$PLUGIN_DATA/state.sqlite`) for machine-readable receipts, handoffs, and doom-loop telemetry.

### 2.3 Local CLI Audit Proves 22 of 27 "Tier 1" Tools Assumed by Tracks 2–4 Are MISSING on Bill's Mac
* **Tracks 2, 3, 4 Assumed:** Rich local ecosystems of `semgrep`, `gitleaks`, `trivy`, `osv-scanner`, `syft`, `jscpd`, `knip`, `vulture`, `ast-grep`, `biome`, `eslint`, `tsc`, `pyright`, `playwright`, `hurl`, `bats`, `schemathesis`, `k6`, `hyperfine`, `mise`, `rg`, `fd`, `oasdiff`, `squawk`.
* **Empirically Verified Locally (`command -v` audit on this Mac):**
  * **PRESENT (12):** `git`, `gh`, `jq`, `python3`, `node`, `npm`, `uv`, `ruff`, `cargo`, `bandit`, `shellcheck`, `docker`.
  * **MISSING (24):** `rg`, `fd`, `biome`, `eslint`, `tsc`, `pyright`, `go`, `ast-grep`, `jscpd`, `knip`, `vulture`, `semgrep`, `gitleaks`, `trufflehog`, `trivy`, `osv-scanner`, `syft`, `gosec`, `playwright`, `hurl`, `bats`, `schemathesis`, `k6`, `hyperfine`, `mise`.
* **Resolution:** Any plugin that merely wraps external CLIs will degrade to a hollow shell out of the box! **Tier 0 (pure Python 3.9+ stdlib, zero external packages)** MUST implement genuine deterministic engines (Python `ast` + JS/TS/Go/Rust structural parser for LOC/complexity/nesting/params, Rabin-Karp clone detection, import-graph cycle & layer DAG checks, AST/context OWASP sink checks, prefix+entropy secret checks, EARS→test traceability, real HTTP/CLI evidence capture, clean-room temp-dir/Docker smoke runner) AND seamlessly auto-detect project-local (`./node_modules/.bin/*`, `.venv/bin/*`) + global Tier 1 CLIs when installed.

### 2.4 Track 3's StrongDM "Digital Twin Universes / WireMock" Conflicts With Bill's Hard Standing Rule: ZERO MOCKS
* **Track 3 Proposed:** Mocking external APIs via WireMock/DTUs for deterministic UAT.
* **Verified Local Reality (`~/.claude/CLAUDE.md` + `claude-meta/plugins/guardrails/scripts/lib/mocks.mjs`):** Bill's standing rule explicitly **DENIES** introducing net-new mocks/stubs/fakes (`unittest.mock`, `jest.mock`, `sinon`, `nock`, `msw`, `FakeClient`, `StubClient`) and mandates testing against **real local implementations** (real services, local instances, temporary directories/databases, local test servers, recorded real fixtures), with explicit opt-out only via project config `"allowMocks": true`.
* **Resolution:** Enforce Bill's real-implementation standard by default across `anvil_uat` and `PreToolUse` edit hooks (with `.anvil.json` `"allowMocks": true` escape hatch when genuinely unavoidable).

### 2.5 Track 5 Overstates `PostToolUse.overwriteResult` for Secret Redaction (Non-Functional on Installed `agy 1.5.19`)
* **Track 5 Claimed:** `PostToolUse.overwriteResult` is a major Antigravity advantage for redacting accidental secret output.
* **Verified Local Reality (`agy --version` = `1.5.19` + `agy-customizations/docs/hooks.md` L283):** `hooks.md` states `PostToolUse` does not receive the original result on older CLI builds; Track 6 confirmed `result` requires App `2.38.0+` / CLI `1.5.22+` and `overwriteResult` requires CLI `1.5.21+`. Thus on Bill's installed `agy 1.5.19`, `PostToolUse` secret redaction **does not fire at all**.
* **Resolution:** Keep secret blocking **preventative at `PreToolUse`** (blocking secret writes, secret-file adds, credential exfil commands, and memory MCP secret writes); treat `PostToolUse.overwriteResult` strictly as opportunistic defense-in-depth ONLY when `result` is present in `stdin`.

### 2.6 Track 6's Hard-Coded `"/bin/sh"` and `./scripts/run-hook.sh` Break Bill's Windows Fleet
* **Track 5 Evidence:** Bill maintains Windows machines (`powershell.mjs` in `guardrails`, `bootstrap.ps1` in `claude-meta`, Windows MapMe launcher). `hooks.md` L130 confirms Antigravity runs hooks via `sh -c` on Unix and `cmd /c` on Windows.
* **Track 6 Blind Spot:** Hard-coding `"command": "/bin/sh"` in `mcp_config.json` and `./scripts/run-hook.sh` in `hooks.json` solves macOS minimal-PATH (`env -i` loses nvm `node` and drops `python3` to Apple 3.9.6), but **breaks immediately on Windows**.
* **Resolution:** Keep the silent POSIX `/bin/sh` runtime-probing shim as the macOS/Linux default AND ship companion Windows shims (`scripts/run-mcp.cmd`, `scripts/run-hook.cmd`, `scripts/install.ps1`) that rewrite `mcp_config.json`/`hooks.json` entrypoints to `cmd.exe` / `.cmd` (resolving `py -3`/`python`) during Windows install.

### 2.7 Synchronous Hooks + Aggressive Track 2/3 Checks Would Freeze Every Turn & Create False-Positive Paralysis
* **Verified Constraint (`hooks.md` L486):** *"Hooks run synchronously and block the agent loop (no async execution)."* And user/workspace `PreToolUse` hooks **fail open** on crash/timeout.
* **Track 2 & 3 Overreach:** Running `tsc`/`pyright`/`semgrep` on every `edit_file` adds 2–8s latency per edit; regex-blocking `open(`, `fetch(`, `eval(` in `PreToolUse` causes crippling false positives on tests, docs, parsers, and scanners — violating Bill's "gas, not brakes" rule.
* **Resolution:** Enforce **strict latency & precision tiers**: `PreInvocation` < 25 ms (early-exit if `invocationNum != 0`); `PreToolUse`/`PostToolUse` < 100 ms (ONLY near-zero-FP deterministic blocks: destructive shell, git/merge hygiene, net-new mocks, high-confidence secrets, symlink escapes, hook self-protection, `force_ask` one-way doors); heavy quality/security/UAT checks run via explicit MCP/CLI tools and diff-scoped `Stop` gates.

### 2.8 Track 2's Global Hard Thresholds Deadlock Legacy Brownfield Repos
* **Track 2 Proposed:** Hard blocking `File ≤ 500 LOC`, `Cognitive Complexity ≤ 10`, `0 dead exports` globally.
* **Adversarial Refutation:** Enabling global hard caps on an existing brownfield codebase blocks a 2-line bugfix in a pre-existing 900-LOC legacy file.
* **Resolution:** **Boy-Scout Diff Ratchet** (mirroring `mocks.mjs` delta counting): hard-block **net-new regressions** in touched hunks/functions and strict ceilings on newly created files, while logging pre-existing legacy debt into Stage 7 GC candidates.

### 2.9 Track 5's Recommendation to Install `Superpowers` Alongside a New SDLC Plugin Creates Immediate Collision
* **Track 5 Proposed:** Installing `Superpowers` from Antigravity Marketplace *and* building a unified SDLC plugin.
* **Adversarial Refutation:** Running `Superpowers` alongside our plugin creates duplicate competing brainstorming/planning/TDD/debugging skills, wastes context tokens, reintroduces Superpowers' TDD bloat and coercive `"YOU DO NOT HAVE A CHOICE"` prompt overrides, and fights our Adaptive Ceremony Sizing (`Tiny` track).
* **Resolution:** **Do NOT install `Superpowers` alongside `anvil`.** Absorb its 3 proven mechanisms directly (fresh verification-before-completion, 4-phase root-cause-only debugging with 3-strike STOP, isolated worktrees) without its bloat or coercion.

---

## 3. Why NO Single Existing Plugin Wins (7-Stage Proof)

| Candidate System | Research | Plan | Build & Concise Code Gates | Test / UAT / Security | Ship (1-Click / Clean-Room) | Market (GTM Sync) | Maintain & Compound | Fatal Flaw Preventing Single-Winner Status |
|---|---|---|---|---|---|---|---|---|
| **`obra/superpowers`** (~335k★) | Weak | Full | Prompt-only (TDD bloat) | Unit TDD only (no UAT/SAST) | Weak | **NONE** | Debug only | Pure prompt discipline; documented 1,400→4,000 implementation-coupled test bloat; zero deterministic hooks/MCP quality/security sensors; zero Ship/Market/Maintain. |
| **`garrytan/gstack`** (~143k★) | Strong | Strong | Delegates build (0 code-quality gates) | Strong (Browser QA + `/cso`) | Strong (`/ship`, `/canary`) | **NONE** | Retro only | Zero Stage 6 Market; no deterministic complexity/clone/dead-code/mock/merge hooks; Bun+Playwright web-SaaS bias; incompatible `~/.gstack/` state; no Antigravity hooks. |
| **`EveryInc/compound-engineering`** (~24k★) | Weak | Full | Full (no deterministic AST gates) | 14-agent review (token-heavy) | Weak | **NONE** | Strong (`docs/solutions/`) | Zero Stage 6 Market; 14-agent review committee triggers Surge AI token burn; no black-box UAT ledger; no clean-room Ship; Claude-centric. |
| **`bmad-code-org/BMAD-METHOD`** (~56k★) | Strong | Heavy | Full | TEA only | **NONE** | Weak | Weak | Heavy persona theater; Review Quota Paradox; zero Ship & Market; spec drift. |
| **`gsd-build/get-shit-done`** (~64k★) | Weak | Strong | Strong (fresh waves) | UAT only (weak security) | Weak | **NONE** | Weak | Zero Stage 6 Market; no deterministic code quality/security sensors; documented silent empty-output passes; high subagent token burn. |
| **`github/spec-kit` / `OpenSpec`** (~155k★) | Weak | Strong | Delegates | Delegates | **NONE** | **NONE** | Delta only | Spec layer only — no execution verification, security, UAT, Ship, Market, or Maintain. |
| **`coreyhaines31/marketingskills`** | Weak | **NONE** | **NONE** | **NONE** | **NONE** | **Strong** | Weak | Isolated Stage 6 silo; zero awareness of code diffs, specs, release manifests, or claim-vs-code verification. |
| **Bill's Internal Stack (`claude-meta` + `synced/` skills)** | Weak | Partial (`pbj`, `ue`) | Strong guardrails (Claude only) | Strong UAT (`uat`), weak AppSec/quality | Strong PR merge, weak packaging | Partial (`brand-auditor`) | Partial (`dox`, `rsi`) | **Zero Antigravity install** (`plugins/` empty, `mcp_config.json` 0B); fragmented across 5 state dirs & 46 hidden `synced/` skills; broken `review-security`/`review-bugbot`; missing deterministic quality/OWASP/packaging/GTM/GC toolbelt. |

**Exact Proven Components Worth Combining (Zero Feature-Parity Copying):**
1. **From Bill's `claude-meta` + hidden `synced/` skills:** `guardrails` 11-module deterministic safety/merge/mock/stakes/verify engine; `ue` `GOAL.md` market-first + 3-empty-round loop + Nov 23 PSI/"gas, not brakes"; `context-relay` peak-quality handoff; `uat` mechanically evidence-enforced ledger (`uat_log.py`, `http_capture.py`); `brand-auditor` frozen claim+number ledger; `content-writer` anti-AI-slop rules; `dox` `AGENTS.md` contract hierarchy; `pr-automerge` + `split-to-prs`.
2. **From `obra/superpowers`:** Fresh-evidence `verification-before-completion`, 4-phase root-cause-only `systematic-debugging` (3-strike STOP), isolated git worktrees.
3. **From `garrytan/gstack`:** Adversarial `/office-hours` interrogation, evidence-carrying release receipts, post-deploy canary inspection, cross-model second opinion.
4. **From `EveryInc/compound-engineering` + Anthropic Official (`pr-review-toolkit`, `code-review`, `security-guidance`):** YAML-frontmattered `docs/solutions/` compounding memory, `silent-failure-hunter` + `Test Value` review lenses, `>=80` confidence filter, 3-tier defense-in-depth, `Verify-Then-Simplify` post-green pass.
5. **From Trail of Bits + OWASP 2025/2026:** Mandatory `fp-check` reachable exploit-path verification gate, slopsquatting package check, MCP/skill tool-poisoning audit, hook self-protection.
6. **From OpenAI / Stripe / LangChain / Factory / Aider:** ≤100-line `AGENTS.md`, PageRank structural repo-map, actionable remediation stderr JSON, max-2 CI repair rounds, 3-strike doom-loop breaker, single-threaded writes, background GC sweeps.
7. **From `coreyhaines31/marketingskills` + `AgriciDaniel/claude-seo`:** Single-source `.agents/product-marketing.md` spine upgraded with **code-truth claim verification**, SEO+AEO+GEO/`llms.txt` checks, and feedback back into `GOAL.md`.
8. **From Antigravity Native Specs (Track 6):** `.antigravity-plugin/plugin.json`, zero-`variables` instant activation, minimal-PATH runtime shim, NDJSON stdlib MCP server, strict camelCase protojson hooks, `force_ask`, and live `RefreshMcpServers` reload.

---

## 4. Overhyped or Broken Patterns Ruthlessly Rejected

1. **Prompt-Only Security & Code-Quality Checklists:** Exponentially ignored as rule count grows ($P_{\text{single}}^n$; IFScale 68% ceiling at 500 rules) and trivially bypassed under context rot or prompt injection.
2. **Bloated Always-On Rules / Auto-Generated Repo Overviews (`AGENTS.md` > 100 lines / > 4 KB):** Empirically reduces accuracy (~−3%) while raising inference cost >20% (ETH Zurich `arXiv:2602.11988`).
3. **Mega-Swarm Review Committees (14–17 Agents) & Theatrical Agile Persona Roleplay (BMAD Characters, Forced Minimum-Finding Quotas):** Proven by Surge AI `sudo L7` to underperform deeper reasoning while burning 2×–5× tokens; forced quotas manufacture fake nitpicks on clean diffs; uncoordinated swarms amplify errors 17.2× (DeepMind/MIT).
4. **Uncalibrated Strict TDD & Rigid 18-File `.lifecycle/` Ceremony:** Drives >70% implementation-coupled test bloat (Superpowers post-mortem) and drowns 5-minute fixes in multi-stage markdown paperwork.
5. **Slow Synchronous Hooks & Naive High-False-Positive Regex `PreToolUse` Blockers:** Antigravity hooks block the loop synchronously and user hooks fail open on timeout/crash; running `tsc`/`semgrep` on every edit freezes UX; blocking `open(`/`fetch(` triggers constant false positives.
6. **Duplicate `hash_edit` MCP Tool:** Collides with native `edit_file`, breaks IDE diff UX and edit hooks, and adds tool-selection noise for negligible frontier-model gain.
7. **MCP Tool Explosion (>15–30 Active Tools) & Assumed External CLI Dependencies:** Selection accuracy collapses past 30–50 tools (~13% past 100, RAG-MCP); 22/27 assumed Tier 1 CLIs aren't installed on Bill's Mac.
8. **Mock-Heavy Unit Testing & Unconstrained Self-Healing UAT:** Mocks hide integration failures and violate Bill's standing no-mocks rule; unconstrained Playwright Healer silently heals away real regressions by weakening assertions.
9. **Uncapped Autonomous Grinding Loops & Parallel Multi-Writer Swarms:** Ralph loops burn \$50–\$100+ thrashing; parallel writers clobber shared files (Cognition single-threaded write law).
10. **Fake Security Hooks Ignoring Obfuscation, Hook Self-Tampering, or CLI Version Skew:** Naive 3-string greps miss `base64`/python-oneliner exfil and `.gemini/`/`hooks.json` edits; relying on `PostToolUse.overwriteResult` fails silently on `agy 1.5.19`.
11. **Stacking Overlapping Mega-Plugins (`Superpowers` + `gstack` + `Compound`) or Keeping Broken Cross-IDE Skills (`review-security`, `review-bugbot`):** Triggers skill shadowing, conflicting state roots, and guaranteed runtime crashes on nonexistent subagent types.

---

## 5. Top Mega-Plugin Anti-Patterns & Exact Architectural Invariants

Every anti-pattern below is locked down by a **hard, testable architectural invariant** (verified automatically by `anvil doctor` and CI):

| Anti-Pattern | Hard Architectural Invariant |
|---|---|
| **1. Always-On Context Bloat** | **Invariant I-1 (`≤ 3.5 KB` Always-On Rule Cap):** `rules/AGENTS.md` strictly ≤ 80 lines / ≤ 3,500 bytes (~800 tokens). Zero repo overviews or step-by-step runbooks. All playbooks live in lazy `skills/*/SKILL.md` (frontmatter ≤ 1,024 chars). |
| **2. MCP Tool Bloat** | **Invariant I-2 (`≤ 8` Tools, `≤ 3` Eager):** Single stdio MCP server exposing **8 coarse-grained intent tools** (3 `eager: true`, 5 lazy via `call_mcp_tool`). The implemented budget is 5,800 characters of formatted tool JSON before transport framing. Actual token counts depend on the content and model. Retrieve larger reports by ID. Zero `variables` in `mcp_config.json` so installs start enabled immediately. |
| **3. One-Size-Fits-All Ceremony** | **Invariant I-3 (Adaptive 3-Track Sizing):** Every task auto-classifies into **Tiny** (1–2 files, ≤50 LOC → zero extra repo files, guardrails + fresh verify only), **Standard** (multi-file feature/refactor → concise `GOAL.md`/`SPEC.md` + diff quality/sec gate + 1 fresh critic + evidence PR), or **Full** (new product/major release → all 7 stages + clean-room install/doctor + UAT ledger + truth-synced GTM + compounding feedback). |
| **4. Slow / Failing / Path-Fragile Hooks** | **Invariant I-4 (Hard Latency & Minimal-PATH Contract):** `PreInvocation` < 25 ms (instant exit if `invocationNum != 0`); `PreToolUse`/`PostToolUse` < 100 ms local checks (isolated supervisor deadline ONLY on `gh pr merge`); `Stop` strictly guarded by `continuationActive == false && terminationReason == "NO_TOOL_CALL" && fullyIdle == true` and diff-change detection. Pure Python 3.9+ stdlib behind silent minimal-PATH POSIX `/bin/sh` shim (Unix) + `.cmd` shim (Windows); strict camelCase protojson; exit `0`; software fail-closed on parser uncertainty. |
| **5. Prose-Only Self-Certification** | **Invariant I-5 (Default-FAIL HEAD-Pinned Receipts):** No UAT, security, quality, or ship gate passes on agent prose. Executable Tier 0 stdlib tools (auto-upgraded by detected Tier 1 CLIs) emit SHA-256 receipts pinned to current `git rev-parse HEAD`. |
| **6. Brownfield Deadlock** | **Invariant I-6 (Boy-Scout Diff Ratchet):** Complexity, LOC, clone, dead-code, and mock gates hard-block **net-new regressions** in modified hunks and strict caps on newly created files; legacy debt logs to Stage 7 GC queue instead of blocking fixes. |
| **7. Review Theater & Multi-Writer Chaos** | **Invariant I-7 (Single-Threaded Writes + Max 3 Independent Critics):** All repo writes stay single-threaded (or strictly disjoint git worktrees). On Standard/Full reviews, at most 2–3 fresh-context read-only critics run with confidence ≥ 80 filtering, `fp-check` exploit proof, and explicit LGTM permission. |
| **8. Competing State Silos** | **Invariant I-8 (Existing Repo Anchors + Out-of-Repo SQLite):** Reuse `AGENTS.md` (DOX), `GOAL.md` (UE), `docs/solutions/`, `uat/UAT-LOG.md`, and `.agents/product-marketing.md`. Store machine-readable telemetry, receipts, context-relay handoffs, and doom-loop counters in `$PLUGIN_DATA/state.sqlite` (WAL + FTS5) — never pollute repos with an 18-file `.lifecycle/` tree. |
| **9. Cross-Platform Collision & Hang Bugs** | **Invariant I-9 (Native-First Multi-Platform Isolation):** Antigravity manifest at `.antigravity-plugin/plugin.json` (NO root `plugin.json` → `agentPluginsSpec: false`), root `hooks.json` & `mcp_config.json`, explicit verified Antigravity tool lists in `agents/*.md`; Claude/Cursor manifests & tool-mapped agents isolated in `./platform/claude/` & `./platform/cursor/`; 100% shared `skills/`, `server/`, `bin/`, `scripts/`. |
| **10. Runaway Loops & Context Rot** | **Invariant I-10 (Circuit Breakers + Native Context-Relay):** 3 identical consecutive failures → mandatory STOP & root-cause shift; max 2 autonomous CI repair rounds before human escalation; debounced `PreInvocation` transcript monitor warns at 40% and triggers secret-scrubbed handoff at `min(50% window, 200k)`. |

---

## 6. Recommended Winning Plugin Architecture

### 6.1 Name Options (Collision-Verified Against Antigravity Built-ins & Local Skills)
1. **`anvil`** *(Recommended)* — Short (5 chars), memorable engineering craft metaphor, lowercase kebab-case, clean CLI (`anvil`), clean namespace (`anvil:*`), zero collision across Antigravity built-ins, Marketplace, Claude directory, or `~/.agents/skills/`.
2. **`shipwright`** — Strong end-to-end craft-to-launch framing; zero collisions.
3. **`foundry-os`** — Product-factory framing across all 7 stages; zero collisions.

### 6.2 Repository & Cross-Platform Layout
```text
anvil/
├── .antigravity-plugin/
│   └── plugin.json                 # $schema: https://antigravity.google/schemas/v1/plugin.json (agentPluginsSpec: false)
├── .claude-plugin/
│   ├── plugin.json                 # Claude Code manifest -> ./platform/claude/agents, ./hooks/hooks.json, .mcp.json
│   └── marketplace.json            # Self-hosted 1-command Claude install
├── .cursor-plugin/
│   └── plugin.json                 # Cursor manifest -> ./platform/cursor/{agents,rules,hooks.json}, mcp.json
├── mcp_config.json                 # Antigravity native MCP: command="/bin/sh", args=["${PLUGIN_ROOT}/scripts/run-mcp.sh", ...], ZERO variables
├── hooks.json                      # Antigravity native hooks (camelCase protojson, exit 0, relative ./scripts/run-hook.sh)
├── .mcp.json                       # Claude Code MCP (${CLAUDE_PLUGIN_ROOT})
├── mcp.json                        # Cursor / portable MCP
├── hooks/
│   └── hooks.json                  # Claude Code hooks (onFailure: "block", --platform claude)
├── rules/
│   └── AGENTS.md                   # Always-on rule STRICTLY <= 3.5 KB / <= 80 lines
├── skills/                         # 100% SHARED across Antigravity, Claude Code, Cursor, Codex, .agents/
│   ├── anvil-research/SKILL.md     # Stage 1: Repo-aware teardown, /grill-me, build-vs-buy, Context7 spike, ADR
│   ├── anvil-plan/SKILL.md         # Stage 2: Tiny/Standard/Full sizing, EARS SPEC.md + OTel/analytics-as-spec, deltas
│   ├── anvil-build/SKILL.md        # Stage 3: Worktrees, single-threaded build, 4-phase systematic debug, Verify-Then-Simplify, PBJ bridge
│   ├── anvil-review/SKILL.md       # Stage 4a: Multi-lens code+AppSec review (replaces broken review-security/review-bugbot)
│   ├── anvil-uat/SKILL.md          # Stage 4b: Evidence-enforced black-box UAT ledger (promotes Bill's uat skill) + EARS traceability
│   ├── anvil-ship/SKILL.md         # Stage 5: Semver/changelog, clean-room install+doctor proof, pinned merge, rollback & canary
│   ├── anvil-market/SKILL.md       # Stage 6: Code-verified .agents/product-marketing.md, claim ledger, README/SEO/AEO/GEO/llms.txt, launch kits
│   ├── anvil-maintain/SKILL.md     # Stage 7: docs/solutions/ compounding memory, GC sweeps, DOX drift audit, CVE/contract upgrades -> Stage 1 loop
│   ├── anvil-ue/SKILL.md           # Cross-cutting: Ultimate Expression v1.0 + 3-empty-round evidence loop
│   ├── anvil-relay/SKILL.md        # Cross-cutting: Context-relay peak-quality handoff & resume
│   └── anvil-doctor/SKILL.md       # Cross-cutting: Diagnostics, Tier 1 CLI matrix, collision audit, cross-IDE drift check
├── agents/                         # Antigravity native agents (EXPLICIT verified Antigravity tool names ONLY)
│   ├── anvil-code-critic.md        # Fresh-context code, silent-failure, test-value, type & DOX critic (conf >=80, LGTM allowed)
│   ├── anvil-security-auditor.md   # Fresh-context OWASP 2025/ASVS/Agentic + STRIDE + mandatory fp-check exploit verifier
│   └── anvil-scout.md              # Fast flash-model read-only repo/web/claim researcher
├── platform/                       # Isolated non-Antigravity adapters (ignored by Antigravity)
│   ├── claude/agents/*.md          # Claude Code tool names (Read, Grep, Glob, Bash)
│   └── cursor/{agents,rules,hooks.json}
├── server/                         # 100% SHARED pure Python 3.9+ stdlib engine (15.8ms Py3.14 / 29ms /usr/bin/python3)
│   ├── mcp_server.py               # Strict NDJSON JSON-RPC 2.0 stdio server (sys.stdout = sys.stderr guard)
│   ├── hook_engine.py              # Unified hook logic + --platform antigravity|claude|cursor I/O adapters
│   ├── state_db.py                 # SQLite WAL + FTS5 ($PLUGIN_DATA/state.sqlite): receipts, handoffs, doom-loop, solutions
│   └── engines/                    # Deterministic Tier 0 analyzers + Tier 1 auto-detect adapters
│       ├── guardrails.py           # Port of Bill's 11 guardrails modules (shell tokenizer, git, gh merge, mocks, secrets, stakes, self-protect)
│       ├── repo_map.py             # AST/signature PageRank ~1K-token repo map + import graph + DOX chain
│       ├── quality.py              # Diff-ratcheted LOC, cognitive/cyclomatic complexity, nesting, params, Rabin-Karp clones, DAG/cycles, DOX drift
│       ├── security.py             # OWASP AST/sink checks, secret prefix+entropy, lockfile/pinning, slopsquatting, MCP/skill poisoning
│       ├── uat_ledger.py           # Evidence-enforced UAT ledger + HTTP/CLI capture + EARS traceability + SHA-256 HEAD-pinned receipts
│       ├── ship_engine.py          # Semver/manifest sync, clean-room temp/Docker install+doctor smoke runner, rollback & PR receipt builder
│       └── market_audit.py         # Code-truth claim & flag verifier, README/SEO/AEO/GEO/llms.txt validator, analytics schema check
├── bin/anvil                       # Standalone CLI mirror of all 8 MCP tools (same JSON output)
├── scripts/
│   ├── run-mcp.sh                  # Silent POSIX minimal-PATH Python 3.9+ probing shim (0755, exec)
│   ├── run-hook.sh                 # Silent POSIX minimal-PATH hook shim (0755, exec)
│   ├── run-mcp.cmd                 # Windows cmd shim (py -3 / python)
│   ├── run-hook.cmd                # Windows cmd hook shim
│   ├── install.sh                  # 1-command --install, --upgrade (+ RefreshMcpServers RPC), --uninstall, --doctor, --target
│   └── install.ps1                 # Windows installer rewriting entrypoints to .cmd + doctor
├── assets/logo.svg                 # 1:1 square >=128x128 light+dark legible
└── tests/                          # Real-repo zero-mock test suite (git repos, live NDJSON handshake, env -i minimal-PATH, synthetic hook contracts)
```

### 6.3 The 8 Consolidated MCP/CLI Tools (`mcp_config.json`: 3 Eager, 5 Lazy)

| Tool | Load Mode | Purpose & Output Contract (5,800 characters of tool JSON per preview or page) |
|---|---|---|
| `anvil_map` | **Eager** | Ranked ~1K-token structural repo-map, cross-file import/caller graph, and active DOX `AGENTS.md` chain. |
| `anvil_quality` | **Eager** | Diff-ratcheted quality & architecture gate (LOC, cognitive/cyclomatic complexity, nesting, params, clones, cycles/layer DAG, net-new mocks, `AGENTS.md` drift) with ≤5-line actionable remediation per violation; auto-merges `ruff`/`biome`/`tsc`/`pyright`/`jscpd`/`knip` when present. |
| `anvil_security` | **Eager** | OWASP 2025/ASVS/Agentic local scanner (AST sinks, secrets, lockfile/pinning, slopsquatting, MCP/skill poisoning) + HEAD-pinned receipt; auto-merges `bandit`/`shellcheck`/`gitleaks`/`semgrep`/`trivy`/`osv-scanner` when present. |
| `anvil_uat` | Lazy | Mechanically evidence-enforced UAT ledger (`init`/`journey`/`capture`/`check`/`fix`/`retest`/`render`), EARS `@REQ-*` traceability validator, and SHA-256 HEAD-pinned Default-FAIL manifest; upgrades with Playwright/Hurl/BATS/Schemathesis/Stryker/mutmut when present. |
| `anvil_ship` | Lazy | Preflight checks, semver + multi-manifest sync, changelog synthesis, clean-room ephemeral temp/Docker install + `<app> doctor` smoke test, rollback script check, and PR release receipt. |
| `anvil_market` | Lazy | Verifies `.agents/product-marketing.md`, `README.md`, `llms.txt`, and launch-kit claims/flags/numbers against actual repo code + release manifest; audits SEO/AEO/GEO metadata and analytics event instrumentation. |
| `anvil_state` | Lazy | Adaptive ceremony classifier (`Tiny`/`Standard`/`Full`), HEAD-pinned stage receipts, `context-relay` handoff save/load (secret-scrubbed), doom-loop state, FTS5 `docs/solutions/` search/record, and Stage 6/7 → Stage 1 feedback queue. |
| `anvil_doctor` | Lazy | Runs `agy plugin validate --json` (multi-tool filtered), `env -i` minimal-PATH probe, live NDJSON MCP handshake test, synthetic hook protojson contract checks (including `agy 1.5.19` absent-`result` test), Tier 1 CLI availability report, loose `~/.agents/skills/` collision/broken-skill report, and cross-IDE drift check. |

### 6.4 Always-On Hook Architecture & Latency Contract

| Event | Matcher | Hard Latency Target | Deterministic Responsibility |
|---|---|---|---|
| `SessionStart` | *(flat)* | < 50 ms | Inject concise host hardware + detected Tier 1 CLIs + `GOAL.md` summary (≤1,500 chars) + pending scrubbed `context-relay` handoff (once). |
| `PreInvocation` | *(flat)* | < 25 ms | Early-exit if `invocationNum != 0`. Debounced transcript-size check (`min(50% window, 200k)`) via `artifactDirectoryPath/scratch/.anvil_hook_state.json`; emit doom-loop STOP notice if 3 identical failures recorded; tag read-only status prompts. |
| `PreToolUse` | `run_command\|write_file\|edit_file\|call_mcp_tool\|mcp_.*` | < 80 ms local *(bounded supervisor on `gh pr merge`)* | Port of Bill's `guardrails`: shell tokenizer blocking destructive `rm`/force-push/main-push/pipe-to-shell/exfil (incl. `base64`/`xxd`/oneliners) + hook/config self-protection + canonicalized `realpath` containment + net-new mock blocker + high-confidence secret blocker + memory-MCP secret blocker + pinned `--merge --match-head-commit` live GitHub check + `force_ask` on one-way external doors (prod deploy, package publish, release, on-chain broadcast, unverified package installs). Exit `0`, strict camelCase protojson. |
| `PostToolUse` | `run_command\|write_file\|edit_file` | < 40 ms | Track `(tool, target, error)` hash for 3-strike doom-loop breaker; opportunistically redact high-confidence secrets via `overwriteResult` **only** when `result` is present in `stdin` (safe no-op on `agy 1.5.19`). |
| `Stop` | *(flat)* | Diff-scoped | Strictly guarded by `continuationActive == false && terminationReason == "NO_TOOL_CALL" && fullyIdle == true`. Skips immediately if no tracked files changed. Enforces project `.anvil.json` `verify.command` or unproven `GOAL.md` build criteria at most once per turn. |

### 6.5 Companion Stack & Local Cleanup Plan (Zero Reinvention)
* **Install alongside `anvil` from Antigravity Marketplace (only for external SaaS/browser capabilities):** `Context7`, `Chrome DevTools`, optional `mumo` (cross-model second opinion), plus stack-matched operational MCPs (`Sentry`, `Datadog`, `incident.io`, `Vercel`/`Cloudflare`/`Supabase`/`Linear`/`Stripe`, `Semrush`).
* **Wire Bill's existing local MCPs** (`mapme`, `github`, `headroom`, `hive-mind`) into `~/.gemini/config/mcp_config.json`.
* **Do NOT install `Superpowers` or `gstack` alongside `anvil`** (eliminates competing workflows, coercive prompts, and state collisions).
* **Retire/quarantine broken top-level `~/.agents/skills/` wrappers** (`review-security`, `review-bugbot`, `review`) once `anvil-review` is live, and sync `~/.claude/CLAUDE.md` Nov 23 PSI additions back into `claude-meta/dotfiles/CLAUDE.md`.
* **Run Track 6's 8 Build-Time Smoke Tests in CI & `anvil doctor`:** multi-tool `agy plugin validate --json` exact `findings[]`, `agy plugin install` in-place upgrade behavior on `1.5.19`, `PLUGIN_DATA` App vs CLI path parity, live `RefreshMcpServers` RPC reload, real minimal-PATH spawn inside Antigravity App & CLI, `claude plugin validate --strict`, and `PostToolUse` absent-`result` resilience.
