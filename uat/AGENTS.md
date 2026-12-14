# Product acceptance

## Purpose
Preserve the acceptance record for a tested product revision.

## Ownership
This folder owns the generated ledger and log. The server owns validation and the external receipt database.

## Local Contracts
Use the UAT tool to record checks and render the log. Evidence under `evidence/` stays local and is ignored by Git. A checkout of the log alone cannot reproduce the acceptance run.

## Work Guidance
Use a separate fixture for experiments so release history is preserved.

## Verification
Run `anvil uat verify_ears` and `anvil uat finalize` in the project with its original captures or fresh replacement evidence.

## Child DOX Index
No child boundaries.
