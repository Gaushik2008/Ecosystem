# Engineering worklog

## Phase 0 — reconnaissance and baseline

- Goal: verify current base, interfaces, risks, and tests.
- Result: clean `origin/main` at `eebb9c9`; Python 3.10.12 and Node 22.13.1; no `.github` or prior engineering docs found.
- Evidence: `python3 -m pytest -q --tb=short` — 130 passed.
- Next: implement task history without raw task persistence.

## Phase 1 — foreground task ledger

- Goal: make confirmed CLI runs inspectable while retaining current authorization.
- Files: `src/jarvis_hub/tasks.py`, `src/jarvis_hub/cli.py`, `tests/test_tasks.py`, engineering docs, and `.github/workflows/tests.yml`.
- Behavior: versioned, bounded JSON ledger; stable UUID; explicit legal transitions; parameter digest; CLI list/show; recovery marks unlocked active records interrupted and never retries them. Prompts, paths, environment, and command output are excluded.
- Verification: ledger tests 8 passed; full pytest 138 passed.
- Remaining: not a supervisor. Cancellation while running stops through the existing subprocess timeout/interruption handling and records interrupted. No `tasks cancel` operation claims control of another process.
- Commit: `6068f4d`.


## Phase 2 — approval binding and concurrent ledger review

- Goal: reduce offline guessing against persisted approval metadata and verify concurrent writers.
- Change: replace the plain digest with a per-process keyed HMAC over a per-record nonce and approved parameters. It cannot be checked after restart, which matches the policy that interrupted work is never resumed.
- Evidence: full suite 142 passed; Node 6 passed; compileall passed. Ledger-specific tests 12 passed, including 8 simultaneous writers.
- Limitations: storage locks fail fast and callers may retry. Windows/macOS implementations were not run on this Linux host.
- Commit: `a020e8692acd5b24038f4aa032bd2dc2083d3d05`.

## Phase 3 — stabilize host-independent feedback coverage

- Goal: diagnose the failing Python matrix in the first PR CI run.
- Finding: `platform_recommend` intentionally omits feedback score adjustments for unavailable platforms. The test relied on Freebuff being available on the CI host, although local recommendation tests already inject availability.
- Change: make the MCP assertion inject the same deterministic availability probes. Product behavior and MCP contracts are unchanged.
- Files: `tests/test_feedback.py`.
- Evidence: focused feedback suite 5 passed; full suite 142 passed (Python 3.10.12, local loopback enabled); Node adapter suite 6 passed; `compileall` and `git diff --check` passed. Initial Python CI had 1 failure and 141 passes; the follow-up CI run passed Python 3.10, 3.11, 3.12 and Node.
- Commit: `fe5e335` (pushed to `codex/ecosystem-autonomous-20261212`).
- Remaining: Windows/macOS behavior and live providers remain unverified.
- Next: prevent concurrent history inspection from misclassifying a live run as interrupted.

## Phase 4 — distinguish active work from abandoned records

- Goal: make recovery truthful when a second CLI process lists task history during a foreground run.
- Change: hold a per-task OS lock from approval through the terminal transition. Recovery marks an active-looking record interrupted only after acquiring its lock; restart releases the operating system lock automatically. Lock files for pruned terminal history are cleaned best-effort.
- Files: `src/jarvis_hub/tasks.py`, `src/jarvis_hub/cli.py`, `tests/test_tasks.py`, README and engineering architecture/security/worklog/status docs.
- Evidence: targeted task+feedback tests 18 passed; full Python suite 143 passed; Node adapter 6 passed; `compileall`, wheel installation smoke and `git diff --check` passed. Remote CI for `b58e81b` passed Python 3.10–3.12 and Node.
- Remaining: the cross-platform locking API uses existing `storage.writer_lock`; native Windows behavior remains unverified here.
- Commit: `b58e81b1bc846bb0af016bf410bdc38e31bcec9a` (pushed to the PR branch).
- Next: final docs consistency review and verify CI on the documentation checkpoint.

## Phase 5 — DONE — validate records and launch parameters

`9711031` updates `src/jarvis_hub/tasks.py`, `src/jarvis_hub/cli.py` and `tests/test_tasks.py`.
History reads now validate IDs, unique rows, timestamps, platforms, types and size before use.
The CLI checks the task UUID, command, directory, input, environment overrides and timeout
against the original keyed digest after confirmation. Changed plans are cancelled.
`python3 -m pytest -q --tb=short` passed 150 tests and `git diff --check` passed.
Native Windows locks remain unverified. Next, reuse the foreground path for sequential steps.

## Phase 6 — DONE — bounded sequential workflows

`6458fde` adds `src/jarvis_hub/workflow.py`, connects `cli.py`, adds
`tests/test_workflow.py` and extends `scripts/check_install.py`, README,
architecture and security notes. Up to five user-supplied steps share a
directory and require separate approvals. Fixture executables verified
sequence, partial completion and stopping on failure. A first test exposed
private text in JSON. The corrected report omits the flagged input.
Python passed 162 tests, Node passed six, compileall and fresh wheel install
passed. No provider inference was used. Next, handle ledger contention in
production instead of retrying only in tests.

## Phase 7 — DONE — concurrent task recovery

`26459e3` changes `storage.py`, `tasks.py`, `cli.py` and `tests/test_tasks.py`.
Task writers wait up to one second for brief contention. Stack and feedback
locks still fail fast. Recovery checks per-task ownership under the ledger lock,
including creation, and saves one consistent snapshot. Eight simultaneous
writers now succeed without test-side retries. Python passed 164 tests and
diff checks passed. Workflow commit `6458fde` passed remote CI. Long-running
contention can still prevent a status update. Next, add service probe details.

## Phase 8 — DONE — service diagnostics and installed integration checks

`62e1a22` extends `doctor.py`, `cli.py`, `tests/test_diagnostics.py` and README
with service probe timing, HTTP status, error codes and remediation while
preserving the original JSON fields. All 165 Python tests passed, including
ten diagnostics checks. Compilation, fresh wheel installation and MCP smoke
passed. Installed OpenJarvis passed against a local deterministic model and FCC
passed isolated service checks. Startup preview reported a missing jarvis binary
on the default PATH and passed with the sibling OpenJarvis environment on PATH.
CI for `26459e3` passed. Next, review PR #1 and exercise native OS behavior.
Live inference and GUI automation remain unverified.

## Engine Phase 0 — baseline and history

PR #1 at `526d6e5` was open, unmerged, with no review threads or submitted
reviews. Its four CI jobs passed. Fresh Python 3.10.12 pytest passed 165 tests
and Node 22.13.1 passed six. Compared DEVELOPMENT_STATUS.md with `eebb9c9`.
Commit `a020e86` relabeled twelve old 3.10 results as 3.12 without evidence.
Restored the original main entries, retaining separate OpenJarvis 3.12
references. CI checks the built wheel via a glob. Next, implement a supervisor
with durable metadata, volatile prompts and no automatic replay.

## Engine checkpoints — offline planning and workflow recovery

Phase 0 `6719bad` restored the 12 historical Python version labels from
main and replaced the fixed wheel filename. Baseline pytest 165, Node six.
Phases 3–4 `528f4cf` added planner.py, checkpoints.py and focused tests,
updated workflow.py, cli.py, mcp_server.py and test_mcp.py. Offline goal
previews construct bounded graphs without importing model instructions.
Sequential workflow execution authenticates safe local checkpoints. Resumption
requires matching inputs and directory, readiness checks and fresh approval.
The combined pytest selection for planner, MCP, workflow and checkpoints
passed 48 tests. Follow-up checkpoint checks passed 19 including two additional
cases. Graph execution remains outside the preview. Cancellation stops at a
step boundary. Next, verify queued and active work after supervisor loss.

## Engine Phases 1–2 — supervised execution and cancellation

`e04238a` adds supervisor.py, worker.py and tests/test_supervisor.py and
integrates cli.py. A single writer owns up to four POSIX workers and 32
queued jobs. Metadata survives, while task text stays volatile. Each worker
holds the live child handle through termination. No saved PID is signalled.
The separate-process suite passed four initial cases covering queue cancellation,
timeout, unrelated process survival, explicit approval and abrupt daemon loss.
Full pytest passed 191 tests. CI passed for the stacked PR. `9fe8a29` added
failed checkpoint registration cleanup and extra coverage.
Remaining limits include OpenJarvis-only background launches, no recovery
of prompts and no automatic retries. Next, expose event timing and status.

### Cancellation safety follow-up

Added a cancellation marker for foreground runs. Only the task owner observes
it and terminates its own process group. Repeated cancellation is safe. A timeout
now keeps the process leader unreaped while descendants may hold output pipes,
then terminates the group. Workflow resume requires review after a cancelled,
started step. Tests cover second-terminal cancellation and descendant pipes.
The full suite passed 198 Python tests and six Node tests. Native Windows
process handling remains unverified.

## Phase II final integration

Commit `d02ee23` is pushed on `codex/ecosystem-autonomous-engine-v03`. CI run
`49078665446` passed Python 3.10–3.12, Node 22, Windows checkpoint and macOS
checkpoint jobs. Local pytest passed 198 tests. Node passed six. A fresh wheel
and `scripts/check_install.py` passed. OpenJarvis and FCC isolated integrations
passed. Four separate-process supervisor checks passed, including cancellation,
timeout, unrelated process safety and no replay after daemon loss. PR #2 remains
stacked on open PR #1. Next, review approval policy and merge ordering.

## Phase III security review fix — worker descendants

On the rebased PR #3 branch, a disposable provider launcher exposed a cleanup
gap. The worker reaped a launcher that exited before its same-group child,
leaving that child running. Worker completion now uses POSIX `waitid(...,
WNOWAIT)` to retain the leader identity until group termination finishes.
Added a regression test proving the descendant cannot create a delayed marker.
Focused supervisor tests passed nine. Full pytest passed 199 tests, Node six,
compileall and diff checks passed. The new rebase CI run is required before
merge. No automatic replay or persisted task payload was added.

## Phase III durable queue checkpoint

PR #3 merged to main as `19100d91c6836e263e2188c3a485c03e845dbe09` after all
six PR CI jobs passed, including Python 3.10–3.12, Node 22 and Windows/macOS
workflow checkpoints. The process-group cleanup fix is included.

Added an explicitly selected `tasks submit --persist-payload` mode. Payloads
are written separately from metadata in `payloads.json` with private file
permissions. The prompt and directory are removed when a task becomes terminal.
After restart, only approved tasks still in `queued` state with a valid durable
payload are scheduled; running tasks become interrupted, and queued ephemeral
tasks remain blocked. Invalid formats fail closed and are not overwritten. A
disposable two-process test demonstrates durable queued recovery, prompt
retention only during execution and cleanup. Existing interruption/no-replay
behavior remains tested.

Files changed: `supervisor.py`, `tests/test_supervisor.py`, `README.md`,
`DEVELOPMENT_STATUS.md`, and engineering docs. Focused supervisor tests passed
12 after adding rejection of insecure payload file permissions; the complete
Python suite passed 202 tests; Node passed six; compileall,
`git diff --check`, wheel build and actual wheel installation smoke passed.
Durability is opt-in and does not provide exactly-once execution or resumption
of work that has started. Next: commit and open a new PR against main.

Implementation commit `285155d6fc3b822f58958b6675e69b3138163253` is pushed to
`codex/ecosystem-durable-queue-v03`. A follow-up review hardened file type,
ownership and permission validation; full verification now passes 202 Python
tests, six Node tests and build/install checks. Commit
`e38e1b6d11d153c03708e39cf378de010536a673` contains this hardening and is pushed.
PR #4 later merged as `a13ebe451f6d6268b8abc8b51fe8ebc5bd3e34a4` after CI.

## Phase III observability checkpoint — MCP workflow status

After PR #4 merged as `a13ebe451f6d6268b8abc8b51fe8ebc5bd3e34a4`, added
read-only MCP tools `workflow_list` and `workflow_status`. They expose the
authenticated checkpoint metadata, omit approval bindings and task text, and
report abandoned active state in a response copy without rewriting the ledger.
Unknown IDs and extra parameters return tool errors. Updated MCP installation
smokes and README tool reference.

Focused MCP/checkpoint tests passed 27. The full Python suite passed 204 tests,
Node passed six, and compileall/diff checks passed. A fresh wheel build and
`scripts/check_install.py` passed, and isolated `scripts/verify_fcc.py` passed
local service/readiness/routing/version/shutdown checks. OpenJarvis live-client
verification remains blocked because the `jarvis` executable is unavailable.
Commit `f64b0060204f20a5a44c8dab22e54a07fef6bb47` is pushed on
`codex/ecosystem-mcp-workflow-status`; PR #5 later merged as
`3b856458461273ef116ecdcece2d70b1df9482ef` after CI run `49082558892`
passed all six jobs on head `aec6ca8a3ef72933bedba3671ed46497f01b861c`.

## Phase III observability continuation — MCP task discovery

PR #5 merged as `3b856458461273ef116ecdcece2d70b1df9482ef`. Added the
read-only `task_list` MCP tool, returning foreground and background task
history separately. Foreground records are read without writing stale recovery;
approval digests are removed, and prompts are absent from the ledger. Abandoned
work is reported as interrupted in the response copy; untrusted lock files are
reported with `ownership_unverified` and never used to signal a PID. Installation
and OpenJarvis discovery fixtures now expect eleven tools.

Focused MCP/task selection passed 43. The full suite passed 206 Python tests,
Node passed six, compileall, script `py_compile` and diff checks passed. Fresh
wheel build and installation smoke passed. Live OpenJarvis remains unavailable
because `jarvis` is not on PATH. Implementation commit
`03a479749cafe14f27376ac487f1f3abfbd5af7a` is pushed on
`codex/ecosystem-mcp-task-list`; PR #6 is open. CI run `49088270349` passed all
six jobs on head `91823045121cbe42402c84e3e00b1b097c15063a`.
# Phase III — background queue priority

**Objective:** Make approved background work schedulable by bounded priority
without losing compatibility with existing local history or durable queue data.

**Implementation:** Added `--priority 0..9` to `tasks submit` (default 0).
Queued work is scheduled by descending priority with submission order retained
within a priority. History is now version 2. Valid version 1 history and old
durable payload records migrate using priority 0. Priority only affects queue
order; the existing provider/task/directory/timeout approval validation remains
in force.

**Files:** `supervisor.py`, `tests/test_supervisor.py`, `README.md`,
`DEVELOPMENT_STATUS.md`, and engineering architecture, plan, security, next-step,
test-report and worklog documents.

**Verification:** `rtk proxy python3 -m pytest -q tests/test_supervisor.py` —
15 passed. Full `rtk proxy python3 -m pytest -q` — 209 passed. `rtk node --test
tests/freebuff.test.mjs` — 6 passed. `rtk proxy python3 -m compileall -q src`,
`rtk git diff --check`, wheel build, and `scripts/check_install.py` against the
newly built 0.2.0 wheel all passed. PR #7 targets `main`; GitHub Actions runs
`49089312927` and `49089332353` passed all configured jobs, including Python
3.10–3.12 and portable Windows/macOS checkpoint jobs. CI for this final
documentation amendment must be observed before merge.

**Security/compatibility:** Priority is integer-bounded, exact-type checked in
persisted records, and does not authorize execution. Legacy local files migrate
to the least-privileged normal priority. Started work remains non-replayable.
No new dependency or provider capability was introduced.

**Limitations / next:** This only prioritizes the existing POSIX OpenJarvis
background queue; it does not provide priority across providers or workflows.
Push the branch, open a PR against `main`, observe CI, then merge only if all
quality gates pass.
## Payload schema versioning follow-up

**Finding:** Priority changed the durable request shape, but payloads continued
to claim envelope version 1. This made versioning ambiguous and would weaken
future fail-closed migration.

**Change:** New payload writes use version 2. Version 1 accepts only the legacy
request fields and normalizes priority to zero; version 2 requires priority.
Added regressions that reject both mismatched combinations without overwriting
the source file. Updated architecture, README, and security notes.

**Verification:** Focused supervisor suite: 17 passed; full Python suite: 211
passed; Node adapter: 6 passed; compileall, diff checks, wheel build and
isolated wheel installation passed. Remote CI pending. Branch:
`codex/ecosystem-payload-schema-v2`.

**Next:** Run full verification, push, open PR, and merge only after checks pass.

## Workflow cancellation propagation

The CLI now propagates cancellation from an authenticated running workflow to
its active foreground task. It persists the workflow `cancelling` state, releases
the checkpoint lock, then uses the existing task cancellation marker. The task
owner retains responsibility for safe process-group cleanup. This avoids nested
ledger locks and arbitrary PID signaling.

Added a separate-process regression: a disposable provider blocks, a second CLI
requests workflow cancellation, and the test verifies the foreground task and
workflow both reach `cancelled`. Focused checkpoint and supervisor tests passed
27; the full Python suite passes 213. Node, compile, packaging and remote CI are
pending. Next: run broad verification, push and open a PR.

## Workflow watch

Added `jarvis-hub workflows watch ID`. It streams JSON Lines for changed
authenticated public snapshots and exits at a terminal state. The read path
does not persist stale-owner observations and exposes no binding, prompt or
provider output. The focused checkpoint suite passes 10 and the full Python
suite passes 214. Node passed six; compileall, diff check, wheel build and fresh
wheel install smoke passed. CI runs `49091200377` and `49091217845` passed all
configured jobs, including Python 3.10–3.12 and Windows/macOS checkpoint jobs.
The FCC fixture also passed in a disposable editable-install environment: local
startup, health, routing, client version and shutdown; no model inference.

## Dependency-aware workflow execution

Added repeated `--depends-on STEP=PREREQUISITES` declarations. The CLI validates
step references, self/duplicate edges, and cycles before proposing or launching
work, then schedules ready tasks in stable topological order. Steps retain their
original input IDs and dependency edges in authenticated checkpoints; resume
requires the same graph. Existing invocations still form the same linear chain.
Execution remains serial, and every step retains separate approval, because all
steps share a workspace.

Focused workflow and checkpoint suites pass 28, including topological order,
cycle and invalid-reference rejection, and changed-graph resume rejection. The
first full-suite run had one fixture failure because a mocked checkpoint step
lacked `depends_on`; updating the fixture resolved it. The full rerun passes
220 tests. Node passed six; compileall, diff checks, wheel build and isolated
wheel install passed. A local CLI DAG preview returned `execution_order` and
edge metadata; no providers were available, so execution was not attempted. CI
runs `49092596126` and `49092613659` passed Python 3.10–3.12, Node and portable
checkpoint jobs on Windows/macOS. Next: record the run and merge after final
review.

## DAG terminal-state correction

Post-merge review found that workflow success was keyed to the highest
input-numbered step, which can finish before lower-numbered dependents in a
custom DAG. This could expose a workflow as succeeded while work remained.
Checkpoint completion now requires every persisted step to be succeeded. A
regression test inspects state while the final-numbered node has completed but
another dependent is still running, and then verifies the final terminal state.

Focused workflow/checkpoint tests: 28 passed; full Python suite: 220 passed;
Node adapter: 6 passed; compileall and diff checks passed. Main post-merge CI
for DAG commit `9a96eb274592e5028a05628040a55754b5f23854` passed run
`49093917691`. Wheel build and isolated install smoke passed. PR #12 merged as
`d05d315bf1a09ae88e6a02cc0d2d52c43b37fbae` after all 10 checks passed in
runs `49094353637` and `49094373799`. Next: harden checkpoint schema validation.

## Authenticated checkpoint schema validation

Added strict structure and type validation for authenticated workflow rows and steps before recovery or lookup. Validation bounds step count, checks UUIDs, timestamps, state names, dependency references and duplicate edges, and rejects cycles. Three tests reseal malformed records with the local test key to prove valid authentication does not bypass structural checks. Focused checkpoint tests pass 14; the full suite passes 223 Python tests and six Node tests. Compileall, diff checks, wheel build and isolated wheel installation pass. PR #13 merged as `8db8be5f51a897f24237235d356e3c1795512707`; all 10 checks passed in runs `49094866640` and `49094871001`, and main run `49095009926` passed.


## Goal plan execution vertical slice

Connected the deterministic offline planner to the existing approved workflow runner through explicit `goal execute`. Stable named dependencies map into the existing 1-based DAG format. Generated launchable steps preserve the source goal so tasks remain useful. Every launch still uses provider readiness, individual confirmation, task history and authenticated workflow checkpoints. Private local-only and manual desktop handoff plans fail closed to `goal plan`. Goal text remains in memory and is absent from workflow checkpoint storage. Focused planner/workflow/checkpoint tests: 50 passed, including five-step fake execution, no-opt-in prevention, handoff/private rejection, and storage redaction. Full suite passed 227 Python tests, Node passed six, compileall and diff checks passed, and wheel installation smoke passed. PR #14 merged as `c9d9ec86c593f2c5d77c21fccf872a120d5d23c1` after runs `49104339095` and `49104342045` passed all 10 checks; post-merge CI run `49104482513` passed.

Packaging follow-up: added an installed-console-script check for `goal execute --help`. The first check expected a help description that argparse does not render at that level; after inspecting the actual interface, the assertion was corrected to check `--cwd` and `--json`. A fresh wheel and isolated installation smoke passed.


## Supervisor history file safety

Hardened the read path for background task metadata: the supervisor now verifies the directory and `history.json` with `lstat`, requiring an owned private POSIX directory and an owned private regular file before opening. This aligns metadata with the existing durable payload controls and blocks symlink reads. Existing v1 migration tests now use realistic private file permissions. Added a regression for permissive file mode and symlink preservation. Focused supervisor suite passes 20; full suite passes 229 Python tests and six Node tests; compileall, diff check, wheel build and isolated installation pass. PR #15 merged as `abd1fc1bb72c501e377c6f0346151bfc7883ba57` after all 10 checks passed in runs `49105425668` and `49105429265`.

The initial PR #15 Python 3.12 run exposed a race: a separate CLI saw terminal history before durable payload cleanup completed. `Queue.move` now removes durable payloads before writing terminal history, so reported completion implies prompt cleanup is already done. A deterministic unit regression asserts this write order. After the correction, the focused supervisor suite passes 20 and full Python suite passes 229; Node (6), compileall, wheel build and install smoke pass. The first CI failure was run `49104941210`; corrected runs `49105425668` and `49105429265` passed all 10 checks. PR #15 merged as `abd1fc1bb72c501e377c6f0346151bfc7883ba57`; post-merge run `49105589847` passed.
