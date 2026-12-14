# Engineering checks

## Purpose
Evaluate project files and return the findings used by the lifecycle tools.

## Ownership
Engines own the assessment and its supporting evidence. The parent owns dispatch and storage.

## Local Contracts
- A UAT pass requires the latest passing checks, matching evidence, and complete requirement coverage where a specification exists.
- `uat_revision.py` checks product state at both ends of a built-in capture. A recorded fix requires new passing evidence across the ledger.
- Shipping requires a Git commit, a readable worktree, fresh stage receipts and a matching ledger digest. A commit recording UAT results must preserve the tested product and the evidence behind the receipt.
- Keep optional analyzer integrations separate from the standard-library checks.
- Use `version_sync.py` for manifest inspection, staged edits and verification. Keep `version_toml.py` compatible with Python 3.9. Only edit unambiguous static declarations. Preserve unrelated content, report failed restoration and leave concurrent edits alone. Marketing can use partial evidence. Release gates require a complete scan.
- Doctor must run CLI, MCP and hook probes through the bundle's native launchers with a minimal PATH. On Windows pass the selected Python interpreter and run the relative command from the bundle root.

## Work Guidance
Use a passing control alongside each regression that rejects a release or a check.

## Verification
Run the quality, guard and UAT/ship test modules, then run the self-checks from the repository root.

## Child DOX Index
No child boundaries.
