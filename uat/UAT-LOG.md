# UAT Log: Anvil v1.1.0 Full-Lifecycle Plugin

- **Status:** `PASS`
- **HEAD SHA:** `a61ed5e8f8a64e058325f894d2a88fa452bd3686`
- **Checks Passed:** 6/6
- **Fixes Applied:** 0

## Checks

| Check ID | Journey | Outcome | Evidence | SHA-256 (prefix) | Summary |
| --- | --- | --- | --- | --- | --- |
| `UAT-11-01` | doctor-and-path | **PASS** | `uat/evidence/cli-v11-doctor-1797198698328.txt` | `0e4cc67072c0` | REQ-001 REQ-005 anvil v1.1.0 doctor PASS (agy+claude validate, sqlite quick_check, ~/.local/bin/anvil) |
| `UAT-11-02` | tests-py314 | **PASS** | `uat/evidence/cli-v11-py314-1797198704732.txt` | `d7f727f3aa8b` | REQ-002 REQ-003 REQ-007 23/23 zero-mock tests PASS on Python 3.14.6 (exact tokens, multi-lang JS/TS, symlink CLI) |
| `UAT-11-03` | tests-py39 | **PASS** | `uat/evidence/cli-v11-py39-1797198711109.txt` | `6f5522d04c53` | REQ-002 REQ-003 23/23 zero-mock tests PASS on /usr/bin/python3 3.9.6 |
| `UAT-11-04` | self-quality | **PASS** | `uat/evidence/cli-v11-quality-sec-1797198711393.txt` | `0bde6bc55960` | REQ-004 v1.1.0 full self-quality PASS (26 files, 0/0/0) |
| `UAT-11-05` | clean-room | **PASS** | `uat/evidence/cli-v11-clean-room-1797198712776.txt` | `ecc0bc77b022` | REQ-005 Clean-room isolated-HOME v1.1.0 install + doctor PASS |
| `UAT-11-06` | http-capture | **PASS** | `uat/evidence/http-v11-ls-healthz-1797198712858.json` | `530c7039e438` | REQ-006 Real HTTP capture 200 OK against Antigravity Language Server /healthz |

## EARS Requirement Traceability
- Requirements: REQ-001, REQ-002, REQ-003, REQ-004, REQ-005, REQ-006, REQ-007
- Uncovered: None
