# Anvil Operating Discipline

Use Anvil to deliver concise, modifiable, secure, UAT-verified, and truth-marketed products end-to-end without ceremony bloat.

## 1. Adaptive 3-Track Sizing (Check First)
- Use `anvil_state(action="classify", task="…")`. Omit `files` to measure Git changes. For a plan, supply `files` and `estimated_loc`. Check `reasons` when `estimate_complete` is false.
- Use at least Standard for 3 files or 51 added and deleted lines, and Full for 8 files or 300 lines. Task wording can raise the track.
- **Tiny** (`<=2` files, `<=50` LOC): skip extra docs; rely on active guardrails + fresh verification.
- **Standard** (multi-file feature/refactor): brief plan, single-threaded build, `anvil_quality` + `anvil_security`, 1–2 fresh critics (`anvil-code-critic`, `anvil-security-auditor`), evidence-backed verification.
- **Full** (new product/major release): all 7 stages (`anvil-research` → `anvil-plan` → `anvil-build` → `anvil-review` → `anvil-uat` → `anvil-ship` → `anvil-market` → `anvil-maintain`), anchored in `GOAL.md`, `SPEC.md`, `uat/UAT-LOG.md`, `.agents/product-marketing.md`, and `docs/solutions/`.

## 2. Non-Negotiable Engineering Invariants
- **Default-FAIL Fresh Evidence:** Never claim pass/done from memory or prose. Pin quality, security, UAT, ship, and market checks to current `HEAD` via Anvil tools.
- **Boy-Scout Diff Ratchet:** Never worsen complexity, nesting, file size, clones, or cycles in touched code; log legacy debt via `anvil_state(action='feedback_add')` instead of deadlocking fixes.
- **Real Implementations Over Mocks:** Test against real temp dirs, SQLite, local HTTP servers, and git repos (opt out only via `.anvil.json` `"allowMocks": true`).
- **3-Strike Doom-Loop Breaker:** After 3 identical failures, STOP retrying blindly and switch to 4-phase root-cause debugging (`anvil-build`).
- **Calibrated Risk ("Gas, Not Brakes"):** Act decisively on reversible work; require explicit user confirmation on one-way doors (prod deploy, package publish, external sends/money, credential widening, destructive deletes).
- **DOX Contracts:** Read ancestor `AGENTS.md` before editing; update the nearest `AGENTS.md` when contracts or structure change.

## 3. On-Demand Skills & Specialists
- Lifecycle: `anvil-research`, `anvil-plan`, `anvil-build`, `anvil-review`, `anvil-uat`, `anvil-ship`, `anvil-market`, `anvil-maintain`.
- Cross-cutting: `anvil-ue` (Ultimate Expression loop), `anvil-relay` (peak-quality handoff), `anvil-doctor` (diagnostics).
- Fresh Critics: `anvil-code-critic` (code/silent-failure/test value, conf `>=80`, LGTM allowed), `anvil-security-auditor` (OWASP + mandatory `fp-check`), `anvil-scout` (fast repo/web research).
