# Test report

## Baseline

- Python 3.10.12: `python3 -m pytest -q --tb=short` — 130 passed.

## Feature branch

- Task ledger: 12 tests cover legal transitions, approval binding, cancellation, restart recovery, corruption/version rejection, privacy, file permissions, concurrent writers, and CLI result/history inspection.
- Full Python suite after implementation: `python3 -m pytest -q` — 142 passed (Python 3.10.12, local loopback enabled).
- Focused feedback regression after stabilizing the CI host probe: `python3 -m pytest -q tests/test_feedback.py` — 5 passed.
- Node adapter suite: `node --test tests/freebuff.test.mjs` — 6 passed.
- `python3 -m compileall -q src` and `git diff --check` passed.
- Wheel build and `scripts/check_install.py` passed for `jarvis_hub-0.2.0-py3-none-any.whl` in an isolated installation check.
- Remote CI before the final test-only fix: 3 Python jobs each failed the same environment-dependent feedback assertion (141 passed, 1 failed); Node passed. The fix is pushed as `fe5e335`, but its new remote run is not yet visible.

Loopback fixture tests require local socket permission. A sandboxed full test run is not representative because it blocks local sockets; the escalated local run above passed. No real provider inference or account was used.
