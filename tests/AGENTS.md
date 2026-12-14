# Regression tests

## Purpose
Prove public behavior on real files, repositories, subprocesses, local HTTP and SQLite.

## Ownership
Tests own fixtures and assertions. CI selects the platform matrix.

## Local Contracts
Use temporary roots for mutable state. Keep the default suite runnable without optional host applications or network services.

## Work Guidance
Prove the original failure and include the corresponding successful case.

## Verification
Run `python3 -W error::ResourceWarning -m unittest discover -s tests -v` on both runtime generations specified by the root contract.

## Child DOX Index
No child boundaries.
