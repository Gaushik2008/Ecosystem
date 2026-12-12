# Test report

## Baseline

- Python 3.10.12: `python3 -m pytest -q --tb=short` — 130 passed.

## Feature branch

- Task ledger: `python3 -m pytest -q tests/test_tasks.py --tb=short` — 8 passed.
- Full Python suite: `python3 -m pytest -q --tb=short` — 138 passed.
- The new tests cover legal transitions, approval binding, cancellation, restart recovery, corruption/version rejection, privacy, file permissions, and CLI result/history inspection.
- Node and package smoke checks are scheduled for the final phase.

Loopback fixture tests require local socket permission. No real provider call or account was used.
