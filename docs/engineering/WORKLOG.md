# Engineering worklog

## Phase 0 — reconnaissance and baseline

- Goal: verify current base, interfaces, risks, and tests.
- Result: clean `origin/main` at `eebb9c9`; Python 3.10.12 and Node 22.13.1; no `.github` or prior engineering docs found.
- Evidence: `python3 -m pytest -q --tb=short` — 130 passed.
- Next: implement task history without raw task persistence.

## Phase 1 — foreground task ledger

- Goal: make confirmed CLI runs inspectable while retaining current authorization.
- Files: `src/jarvis_hub/tasks.py`, `src/jarvis_hub/cli.py`, `tests/test_tasks.py`, engineering docs, and `.github/workflows/tests.yml`.
- Behavior: versioned, bounded JSON ledger; stable UUID; explicit legal transitions; parameter digest; CLI list/show; restart recovery marks approved/running records interrupted and never retries them. Prompts, paths, environment, and command output are excluded.
- Verification: ledger tests 8 passed; full pytest 138 passed.
- Remaining: not a supervisor. Cancellation while running stops through the existing subprocess timeout/interruption handling and records interrupted. No `tasks cancel` operation claims control of another process.
- Commit: see the feature branch history after commit.


## Phase 2 — approval binding and concurrent ledger review

- Goal: reduce offline guessing against persisted approval metadata and verify concurrent writers.
- Change: replace the plain digest with a per-process keyed HMAC over a per-record nonce and approved parameters. It cannot be checked after restart, which matches the policy that interrupted work is never resumed.
- Evidence: full suite 142 passed; Node 6 passed; compileall passed. Ledger-specific tests 12 passed, including 8 simultaneous writers.
- Limitations: storage locks fail fast and callers may retry. Windows/macOS implementations were not run on this Linux host.
- Commit: follow-up commit on this branch.
