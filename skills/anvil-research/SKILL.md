---
name: anvil-research
description: >-
  Stage 1 Research: run repo-aware discovery, competitive/prior-art market mapping, build-vs-buy analysis,
  and architectural risk interrogation before planning or coding a Standard or Full task.
---

# Anvil Stage 1: Research & Discovery

Use this skill before committing to architecture on `Standard` or `Full` work. Skip for `Tiny` fixes (`<=2` files, `<=50` LOC).

## Steps
1. **Classify scope & check institutional memory:**
   - Call `anvil_state(action="classify", task="<user request>")` to size the current Git changes. Describe the actual task. The classifier considers whole terms such as “API” and “launch” alongside file and line counts.
   - For upcoming work, pass the planned `files` and `estimated_loc`. The classifier counts those paths without reading them. With only a list, it uses the task and file count and marks the line estimate incomplete.
   - Call `anvil_state(action="solution_search", query="<domain keywords>")` and `anvil_state(action="feedback_list")` so past fixes and open Stage 6/7 feedback inform Stage 1.
2. **Map existing codebase (if brownfield):**
   - Call `anvil_map` to read the ranked structural repo-map, import hubs, and active DOX `AGENTS.md` chain.
   - Set `focus` to a path substring to inspect selected files while retaining their project-wide ranks and links. Compare `total_source_files` (matches) with `project_source_files` (all mapped files). Check source before treating a static import hint as a build dependency.
3. **Market & prior-art scan (for `Full` or new capability):**
   - Delegate parallel read-only lookups to `anvil-scout` when surveying external competitors, libraries, or current APIs.
   - Answer three concrete questions:
     1. What does each leading existing tool/product do best?
     2. Which strengths does **no single system** combine?
     3. Build vs. Buy: what should we wrap/reuse vs. build net-new?
4. **Adversarial interrogation (office-hours check):**
   - Identify the top 3 assumptions that could invalidate the design, plus any **one-way doors** (data model lock-in, external APIs, paid vendors, public breaking changes).
   - Resolve non-derivable product ambiguity with concise, recommendation-led questions (`ask_question` when multiple-choice).
5. **Handoff to Stage 2 (`anvil-plan`):**
   - Record the Market Map and Assumptions in `GOAL.md` (if `Full`) or directly hand the concise findings + ADR summary to `anvil-plan`.
   - Record a `research` receipt via `anvil_state(action="record_receipt", stage="research", status="pass", summary="...")`.
