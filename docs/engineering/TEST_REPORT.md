# Test report

## Baseline

- Python 3.10.12: `python3 -m pytest -q --tb=short` — 130 passed.

## Feature branch

- Task ledger: 13 tests cover legal transitions, approval binding, active-run inspection, cancellation, restart recovery, corruption/version rejection, privacy, file permissions, concurrent writers, and CLI result/history inspection.
- Full Python suite after implementation: `python3 -m pytest -q` — 143 passed (Python 3.10.12, local loopback enabled).
- Focused feedback regression after stabilizing the CI host probe: `python3 -m pytest -q tests/test_feedback.py` — 5 passed.
- Node adapter suite: `node --test tests/freebuff.test.mjs` — 6 passed.
- `python3 -m compileall -q src` and `git diff --check` passed.
- Wheel build and `scripts/check_install.py` passed for `jarvis_hub-0.2.0-py3-none-any.whl` in an isolated installation check.
- Remote CI for `f21ead1` passed the Python 3.10, 3.11, 3.12 and Node jobs. This run includes the host-independent feedback test fix; it predates the final task-lock recovery adjustment.

Loopback fixture tests require local socket permission. A sandboxed full test run is not representative because it blocks local sockets; the escalated local run above passed. No real provider inference or account was used.
