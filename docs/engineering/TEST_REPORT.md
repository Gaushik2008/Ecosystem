# Test report

## Baseline

- Python 3.10.12: `python3 -m pytest -q --tb=short` — 130 passed.

## Feature branch

- Task ledger: 22 tests cover legal transitions, approval binding, active-run inspection, cancellation, restart recovery, corruption/version rejection, privacy, file permissions, concurrent writers, and CLI result/history inspection.
- Initial feature branch suite: 165 passed (Python 3.10.12, local loopback enabled).
- Focused feedback regression after stabilizing the CI host probe: `python3 -m pytest -q tests/test_feedback.py` — 5 passed.
- Node adapter suite: `node --test tests/freebuff.test.mjs` — 6 passed.
- `python3 -m compileall -q src` and `git diff --check` passed.
- Wheel build and `scripts/check_install.py` passed for `jarvis_hub-0.2.0-py3-none-any.whl` in an isolated installation check.
- Remote CI for `d02ee23` passed Python 3.10–3.12, Node 22, and Windows/macOS checkpoint jobs.

Loopback fixture tests require local socket permission. A sandboxed full test run is not representative because it blocks local sockets; the escalated local run above passed. No real provider inference or account was used.

## Installed integration checkpoint at `62e1a22`

- `python3 -m pytest -q tests/test_diagnostics.py` passed ten checks. Service
  outcomes distinguish unreachable, HTTP failure and success with one probe each.
- The twelve workflow tests include real disposable subprocesses for two platform
  commands, a nonzero second exit, cancellation, private input, handoff and
  missing-provider stops. CI for `6458fde` and `26459e3` passed.
- Installed wheel in a fresh Python 3.10 environment. Help, doctor, workflow
  preview and recommendation returned zero. Startup preview returned one when
  jarvis was absent from PATH. With the sibling OpenJarvis environment included,
  FCC and jarvis both had zero preview issues and the command returned zero.
- `scripts/verify_openjarvis.py` passed MCP, CLI, lifecycle and local classifier
  checks. `scripts/verify_fcc.py` passed startup, health, duplicate startup,
  routing, native client version and shutdown. Both services stopped cleanly.

## Phase II final checks at `d02ee23`

- Full Python suite passed 198 tests. Node adapter suite passed six tests.
- `compileall`, `git diff --check`, fresh wheel build and install smoke passed.
- Four separate-process supervisor checks passed, covering cancellation,
  timeout, unrelated process safety, restart and no replay.
- CI run `49078665446` passed Python 3.10–3.12, Node 22, Windows checkpoints
  and macOS checkpoints.

On the rebased branch, the full suite passed 199 Python tests after adding a
provider launcher descendant cleanup regression. The focused supervisor suite
passed nine cases. CI run `49080254244` passed all six jobs.

## Phase III durable queue recovery

- `python3 -m pytest -q tests/test_supervisor.py`: 12 passed, including a
  separate-process restart that resumes an approved queued durable task once,
  confirms active work is interrupted, checks mode 0600 payload storage, and
  verifies payload deletion on completion.
- Symlinked, non-regular or group/world-readable payload files fail closed and
  remain untouched.
- Full `python3 -m pytest -q`: 202 passed.
- `node --test tests/freebuff.test.mjs`: six passed.
- `python3 -m compileall -q src`, `git diff --check`, wheel build, and
  `scripts/check_install.py` against the generated 0.2.0 wheel passed.
- Live provider inference and full background supervisor operation on Windows
  or macOS were not exercised.

## MCP workflow checkpoint inspection

- Focused MCP/checkpoint suites: 27 passed, including no-history reads that
  create no state files, stale-owner reporting without modifying authenticated
  history, prompt/binding omission, malformed argument rejection and existing
  workflow plan/approval contracts.
- Full suite and clean wheel installation are recorded in the latest Phase III
  checkpoint below after this addition.
- With the wheel installed in an isolated Python environment, `scripts/verify_fcc.py`
  passed FCC startup, local health, duplicate start, routing, native client
  version and shutdown checks. No task or model inference was sent.
- `scripts/verify_openjarvis.py` was not run because `jarvis` is absent from
  PATH on this host.

## MCP task list

- Added read-only `task_list`, returning safe foreground and background task
  histories as separate arrays.
- Focused tests cover active-owner reporting without writes, abandoned-run
  observation without persistence, approval digest/prompt omission, strict
  arguments, and empty-state reads with no filesystem creation.
- Full verification follows after the current change is complete.

Final task-list verification: 43 focused MCP/task tests and 206 Python tests
passed; Node passed six. Compileall, `py_compile` for modified integration
scripts, `git diff --check`, wheel build and wheel install smoke all passed.
Live OpenJarvis was not run because its executable is absent.
# Queue priority verification (2026-12-13)

- Focused supervisor suite: 15 passed.
- Full Python suite: 209 passed.
- Freebuff Node adapter suite: 6 passed.
- `python -m compileall -q src`: passed.
- `git diff --check`: passed.
- Wheel build: `jarvis_hub-0.2.0-py3-none-any.whl` built successfully.
- Isolated installation smoke against that wheel: passed CLI, package asset,
  dependency, storage and MCP checks.
- Remote CI: runs `49089312927` and `49089332353` passed all configured jobs:
  Python 3.10–3.12, Node adapter, and portable checkpoint jobs on Windows and
  macOS. The post-merge main run `49089641689` also passed.
- Live OpenJarvis execution: unverified; the executable is unavailable in this
  environment. Native background execution outside POSIX remains unverified.

## Payload envelope version follow-up

- Focused supervisor suite: 17 passed, including v1 legacy payload migration,
  v2 round-trip, and rejection/preservation of mismatched schema shapes.
- Full Python suite: 211 passed; Node adapter: 6 passed.
- Compileall, wheel build, isolated wheel installation and diff check: passed.
- Remote CI: pending.

## Workflow cancellation propagation

- `tests/test_checkpoints.py tests/test_supervisor.py`: 27 passed, including a
  separate CLI process cancelling a disposable running provider task.
- Full Python suite: 213 passed. Node, compile, packaging and remote CI: pending.

The cancellation propagation PR #9 passed GitHub Actions runs `49090744851` and
`49090759955` across Python 3.10–3.12, Node, and Windows/macOS checkpoint jobs;
post-merge main run `49090892316` passed.

## Workflow watch

- Focused checkpoint suite: 10 passed.
- Full Python suite: 214 passed; Node adapter: 6 passed.
- Compileall, diff check, wheel build and isolated wheel install smoke: passed.
- FCC fixture in disposable editable-install environment: startup, health,
  routing, client version, and shutdown passed without model inference. A first
  direct checkout invocation failed because the system interpreter lacked the
  package; rerunning from the isolated environment passed.
- Remote CI runs `49091200377` and `49091217845`: passed all configured checks,
  including Python 3.10–3.12 and Windows/macOS checkpoint jobs.

## Dependency-aware workflow execution

- Focused `tests/test_workflow.py tests/test_checkpoints.py`: 28 passed.
- Coverage includes topological scheduling, invalid/cyclic graph rejection,
  checkpoint dependency persistence, explicit JSON execution order, and
  rejecting a changed graph on resume.
- First full run: 219 passed, 1 fixture failure; the MCP test double lacked the
  new dependency field. After correcting the fixture, full Python suite: 220
  passed.
- Node adapter: 6 passed; compileall and diff check passed.
- Wheel build and isolated installation smoke passed.
- CLI DAG preview returned `execution_order` and dependency metadata. Agent
  execution was not attempted because no provider was available.
- Remote CI runs `49092596126` and `49092613659` passed Python 3.10–3.12, Node,
  and portable checkpoint jobs on Windows/macOS.

## DAG checkpoint terminal state follow-up

- Added a regression that first failed because the workflow became `succeeded`
  while a lower-ID dependent step remained to run.
- Focused workflow/checkpoint tests: 28 passed; full Python suite: 220 passed.
- Node adapter: 6 passed; compileall and diff checks passed.
- Main post-merge CI for DAG commit `9a96eb274592e5028a05628040a55754b5f23854`
  passed as run `49093917691`.
- Wheel `jarvis_hub-0.2.0-py3-none-any.whl` built and passed isolated
  `scripts/check_install.py`.
- PR #12 merged as `d05d315bf1a09ae88e6a02cc0d2d52c43b37fbae`; CI runs
  `49094353637` and `49094373799` passed all 10 checks.

## Authenticated checkpoint schema validation

- Focused checkpoint tests: 14 passed, including three authenticated malformed-record cases for missing fields, invalid state type, and cyclic dependencies.
- Full Python suite: 223 passed; Node adapter: 6 passed.
- Compileall, diff check, wheel build and isolated `scripts/check_install.py`: passed.
- PR #13 merged as `8db8be5f51a897f24237235d356e3c1795512707`; CI runs
  `49094866640` and `49094871001` passed all 10 checks. Main run
  `49095009926` passed.


## Goal execution vertical slice

- Focused planner/workflow/checkpoint suites: 50 passed.
- Five-step generated DAG executed through a deterministic fake provider; each step completed only through the existing approval path.
- Private and desktop handoff executions were rejected. Missing `JARVIS_HUB_ALLOW_RUN=1` prevented launch.
- Raw goal text was absent from the authenticated workflow history file.
- Full Python suite: 227 passed; Node adapter: 6 passed.
- Compileall and diff checks passed; wheel build and isolated install smoke passed.
- PR #14 CI runs `49104339095` and `49104342045` passed all 10 checks;
  post-merge main run `49104482513` passed.

- Fresh wheel build and isolated installation smoke pass, including `goal execute --help` option verification. An initial assertion against non-rendered argparse help text failed and was corrected before the successful rerun.


## Supervisor history file safety

- Before the cleanup-order follow-up, focused supervisor suite: 19 passed and full Python suite: 228 passed; Node, compileall and wheel installation smoke passed.
- CI run `49104941210` exposed a race in `test_opt_in_durable_queue_recovers_only_unstarted_work`: terminal history could be observed before payload cleanup.
- After correcting write order, focused supervisor suite: 20 passed; full Python suite: 229 passed; Node adapter: 6 passed.
- Compileall, diff check, wheel build and isolated `scripts/check_install.py`: passed.
- Corrected PR #15 head passed all 10 checks in runs `49105425668` and
  `49105429265`; merged as `abd1fc1bb72c501e377c6f0346151bfc7883ba57`.
- Post-merge main run `49105589847` passed.

## SQLite recovery and provider contracts

Linux offline suites passed 256 tests for PR #20 and 258 for #21. Main after
#20 exposed WAL initialization contention. The fix reduced observed lock errors
from 9 to 0 in separate runs of 800 concurrent writes. The provider suite passed
279 tests with the storage changes and 298 with the serial workflow policy.
Six Node tests, compilation, wheel and isolated installation passed. Installed
FCC passed the disposable health and version smoke without inference.

## Secure review foundation · `codex/review-sandbox`

- Focused review/provider/artifact/deterministic-verification suites: 87 passed.
- Full Python suite: 469 passed; Freebuff Node suite: six passed.
- `compileall`, `git diff --check`, wheel build and isolated wheel installation
  smoke: passed.
- Linux Bubblewrap regression probes verified read-only sealed artifacts,
  workspace/Git/home and credential invisibility, blocked host loopback, runtime
  and output bounds, and fail-closed behavior when isolation is unavailable.
- Eight sandbox startup probes: median 12.13 ms, mean 12.06 ms. This measures
  the disposable `/usr/bin/true` isolation probe only, not model-review latency.
- No provider is wired to this runner; no model inference, workflow review
  integration, Windows/macOS sandbox, or production verification was performed.
- PR #31 passed all ten configured checks in runs `49250842485` and
  `49250885682`, then merged at `023a708686b461b049cc267cc9e1edba1ca6b180`.
  Post-merge main run `49251206343` passed.

## Sandboxed deterministic review protocol fixture · `codex/sandbox-fixture-review`

- Focused review suite: 26 passed, including a real sandboxed fixture invocation,
  real timeout and output-overflow behavior, schema and evidence rejection,
  artifact hash mismatch, workspace/home/credential invisibility, read-only
  staged inputs, and network denial.
- Full Python suite: 476 passed; Node suite: six passed.
- Compileall, diff check, wheel build and isolated wheel installation smoke:
  passed.
- The fixture always returns `inconclusive`. No AI inference or workflow
  completion integration was performed. All live provider adapters remain
  unavailable for restricted review.
