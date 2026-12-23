---
name: anvil-market
description: >-
  Stage 6 documentation and launch review. Compare product version labels, CLI options, event names,
  local links and HTML metadata with project files. Collect separate evidence for behavior and performance.
---

# Anvil Stage 6 · Public claims and launch evidence

## Prepare a claims ledger

Call `anvil_market(action="init", product_name="<name>")` to create `.agents/product-marketing.md` if absent. Identify the intended user, the job they need to do and what distinguishes this release. Give each public claim a source, test result or pending status. Keep setup steps specific to the edition being distributed.

Write a product version on its own line, starting with `Version` or `Versión`. Include prerelease and build suffixes. Write each analytics name on its own line in the marketing file, for example `` - event: `Export finished` ``.

## Run the static checks

Call `anvil_market(action="audit")` and read the findings, `docs_checked` and `html_pages_checked`.

- In `README.md`, `.agents/product-marketing.md` and `llms.txt`, check standalone long options in backticks and product version labels. The audit compares spelling against scanned source and readable release declarations. Run `anvil_ship(action="version_sync")` to check all declarations.
- Compare event names with complete quoted strings. Review dynamic names with the implementation owner. A string in a file can be unrelated to an event.
- Fix broken inline links to repository files or directories. Check published site routes, anchors and external links separately.
- Inspect the title, description, Open Graph title and JSON-LD findings for static pages. Validate structured data and the deployed page separately.

## Verify the user experience

1. Install the release in a clean profile. Follow the README and record the command, output and version. Check generated help and the subcommand that accepts each option.
2. Exercise each declared event with disposable data and confirm the name and payload arrive in a test destination.
3. For a performance claim, retain the workload, environment, measurement command and results. A link to a benchmark only locates the file.
4. Draft release notes and channel copy from supported claims. Obtain authorization before sending anything externally.
5. Record observed friction using `anvil_state(action="feedback_add", title="<observed problem>", source_stage="market")` for the next review.
