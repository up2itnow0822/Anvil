---
name: anvil-market
description: >-
  Stage 6 Market & GTM: build and mechanically code-verify .agents/product-marketing.md, README.md, llms.txt,
  SEO/AEO/GEO metadata, analytics instrumentation, and zero-slop launch kits synchronized with shipped code.
---

# Anvil Stage 6: Code-Truth Marketing & Launch Kit

Never ship marketing claims that drift from the real codebase. Every version, CLI flag, benchmark, link, and analytics event is verified mechanically against repository ground truth.

## Steps
1. **Initialize or Update the Single-Source Marketing Spine:**
   - Call `anvil_market(action="init", product_name="<name>")` to create `.agents/product-marketing.md` (if absent).
   - Define concrete ICP, one-line positioning, verified differentiation (from `GOAL.md` Market Map), a **Verified Claims Ledger** (every number/claim tied to a file or test output), and declared analytics events (`- event: <name>`).
2. **Author Conversion-Ready Public Docs & `llms.txt`:**
   - Ensure `README.md` opens with clear positioning, a copy-pasteable 1-command install + verify block, architecture summary, and zero AI-slop hype phrases.
   - For public tools/sites, maintain `llms.txt` (concise machine-readable product index for AI discovery/GEO) and verify `<title>`, meta description, OpenGraph, and JSON-LD on web pages.
3. **Run Code-Truth Verification Gate:**
   - Call `anvil_market(action="audit")` to check:
     - Documented `--flags` actually exist in source code.
     - Claimed versions match repo manifests (`plugin.json` / `package.json` / `pyproject.toml`).
     - Relative doc links resolve cleanly.
     - Declared analytics events exist in source code.
     - Zero AI-slop filler phrases and valid HTML SEO/AEO tags.
4. **Draft Launch Distribution Kit (Draft Only Until User Approves External Sends):**
   - Prepare concise channel drafts (GitHub Release notes, HN/Product Hunt/social summaries) pulling exclusively from the Verified Claims Ledger. Never post externally without user approval.
5. **Feed Launch Learnings Back to Stage 1:**
   - Record post-launch adoption gaps or user friction with `anvil_state(action="feedback_add", title="<observed problem>", source_stage="market")` to inform the next `anvil-ue` review round.
