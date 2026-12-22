---
name: anvil-uat
description: >-
  Stage 4b UAT: run mechanically evidence-enforced black-box User Acceptance Testing against the real running
  product (CLI, HTTP/API, browser, clean-room install) with EARS REQ-* traceability and HEAD-pinned receipts.
---

# Anvil Stage 4b: Evidence-Enforced Black-Box UAT

Unit tests prove internal code; UAT proves the real product works as its user will experience it. Anvil's `anvil_uat` tool **mechanically refuses** passing checks without fresh, non-empty, post-fix evidence files.

## Steps
1. **Initialize the UAT Ledger:**
   - Commit the product under test first. Keep the state database and test output outside the working tree or ignored. Capture tools check product changes before and after running.
   - Call `anvil_uat(action="init", title="<product/feature>", journeys=["install-and-run", "core-happy-path", "security-and-negative-cases", "upgrade-path"])`.
2. **Exercise Real User Journeys (Black-Box, Zero Mocks):**
   - **CLI / Scripts:** Run real commands with `anvil_uat(action="capture_cli", name="<slug>", command=[...])`.
   - **HTTP / APIs:** Hit the live local server with `anvil_uat(action="capture_http", name="<slug>", url="http://127.0.0.1:...", method="...")`.
   - **Web UI (if applicable):** Delegate live browser verification to Antigravity's `browser` subagent (or Chrome DevTools MCP) and save evidence artifacts under `uat/evidence/`.
   - Always include at least one **negative/security abuse test** (invalid input, blocked exploit, unauthorized access, or missing config recovery).
3. **Record Every Check Against Evidence:**
   - Call `anvil_uat(action="record_check", check_id="UAT-01", journey="...", outcome="PASS|FAIL", evidence_path="uat/evidence/...", summary="...", req_ids=["REQ-001"])`.
   - If a check FAILS: fix the real bug, call `anvil_uat(action="record_fix", check_id="UAT-01", description="...")`, rerun every check whose PASS predates that fix, capture **new** post-fix evidence, and record a fresh `PASS` (reusing pre-fix or failing evidence is mechanically rejected).
4. **Verify Traceability & Finalize:**
   - Call `anvil_uat(action="verify_ears")` if `SPEC.md` exists to ensure 100% `REQ-*` coverage.
   - Call `anvil_uat(action="finalize")` to render `uat/UAT-LOG.md` and emit the SHA-256 HEAD-pinned `uat` receipt.
   - In a fresh checkout with the original ledger and evidence, call `anvil_uat(action="revalidate")` to check the candidate without editing the log. It records the result locally and does not rerun captured commands. Check `capture_heads` for stamped evidence, `recorded_heads` for check records and `head_sha` for the current revision.
   - Proceed to `anvil-ship` only after the current evidence passes. A source change requires new captures.
