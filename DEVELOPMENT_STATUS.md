# Ecosystem development log

Work on main, 2026-12-12. Both requested branches began at 7a4761e. Backup branch `backup/main-20261212-7a4761e` is on GitHub. The unchanged baseline passed 49 tests on Python 3.10. Loopback permission is needed for the HTTP tests.

## Phase 1 completed — integrate read-only delegation into MCP and CLI

[Implementation 042a3f7](https://github.com/Gaushik2008/Ecosystem/commit/042a3f7346897cca3bf37db6c7d5ba494a2905dc)

Integrated feature/delegate (35045e0). Recommendations can now produce a concrete hand-off. The proposal never executes. Approval goes through platform_run with a specific platform so a second ranking cannot redirect the launch. Added machine-readable Freebuff configuration and isolated test settings.

Python 3.10 passed 53 tests. Four new regression cases failed before the fixes. Approval still depends on client behavior and the environment opt-in. Next up is process lifecycle and recovery for the stack launcher.

Changed files include `README.md`, `config/jarvis-system-prompt.md.example`, `src/jarvis_hub/cli.py`, `src/jarvis_hub/delegate.py`, `src/jarvis_hub/mcp_server.py`, `tests/conftest.py`, `tests/test_mcp.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 2 completed — track stack ownership and recover failed launches

[Implementation 27fbefb](https://github.com/Gaushik2008/Ecosystem/commit/27fbefbfb1aa6d65621f65f457544848d29d7611)

Stack writers now take an OS lock and replace the state file atomically. Startup failures trigger cleanup. A living service with an unavailable health endpoint blocks duplicate starts. Status uses one request per endpoint. Linux shutdown checks the boot ID, process start ticks and group. The DO.IT directory can also come from stack.json.

Python 3.10 passed 62 tests, including nine additional stack cases. OpenJarvis's Python 3.12 MCP client initialized, listed five tools and called platform_delegate for a manual hand-off. Linux requires /proc and will leave older unverified live records alone. Windows and macOS process handling remains untested here. Next up is classifier and MCP input handling.

Changed files include `README.md`, `src/jarvis_hub/stack.py`, `src/jarvis_hub/storage.py`, `tests/conftest.py`, `tests/test_stack.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 3 completed — keep sensitive classification opt-in and recover from invalid inputs

[Implementation 3513e03](https://github.com/Gaushik2008/Ecosystem/commit/3513e035855f5b0882bb34dc09fb6b83b0cb3188)

The classifier skips keyword-sensitive tasks unless explicitly authorized. Loopback requests ignore HTTP proxies, redirects are refused and model responses are limited to 1 MiB. Invalid configuration, malformed profile overrides and unexpected response shapes now fall back without echoing the URL. Invalid MCP parameters leave the server available for the next request.

Python 3.10 passed 79 tests using loopback fixtures. Keyword detection can miss private text. Use --no-llm to keep classification offline. No hosted inference was used. Next up is explicit, local routing feedback.

Changed files include `README.md`, `src/jarvis_hub/classifier.py`, `src/jarvis_hub/doctor.py`, `src/jarvis_hub/mcp_server.py`, `src/jarvis_hub/profiles.py`, `src/jarvis_hub/router.py`, `tests/conftest.py`, `tests/test_classifier.py`, `tests/test_mcp.py`, `tests/test_router.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 4 completed — learn routing preferences from explicit local ratings

[Implementation e75bd58](https://github.com/Gaushik2008/Ecosystem/commit/e75bd5843f16d14bf6954b570008e6e5711cb13c)

Added feedback record, show and clear, plus recommend --no-feedback. Only aggregate per-platform capability counts are written. The CLI records with keyword analysis only. CLI and MCP scoring apply a smoothed adjustment up to ten points, shown in the reasons. Sensitive tasks and platforms flagged unavailable retain their scores.

Python 3.10 passed 84 tests. All five new feedback tests initially failed. Tests cover changed rankings, exclusions, corrupt data, clearing, and absence of stored prompts. A shell may retain commands in its history, so rate using generic task descriptions. Next up is bounded execution and real launcher integration checks.

Changed files include `README.md`, `src/jarvis_hub/cli.py`, `src/jarvis_hub/feedback.py`, `src/jarvis_hub/router.py`, `tests/conftest.py`, `tests/test_feedback.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 5 completed — isolate agent input and bound subprocess output during execution

[Implementation cc69d14](https://github.com/Gaushik2008/Ecosystem/commit/cc69d14c191c205f877eefb02dd2e6862a60e5e6)

External tasks now use explicit input or a closed input stream, bounded output readers, UTF-8 replacement, a visible truncation marker and an absolute working directory. Timeout cleanup targets the POSIX process group. EOF cancels interactive confirmation. A leading dash in a prompt is separated from agent options.

Python 3.10 passed 94 tests. The installed OpenJarvis and Claude help screens matched the launch commands. FCC 6.19.39 prepared the expected Claude argument list with synthetic configuration. The Freebuff bridge passed node --check. Live provider inference and Windows child cleanup remain unverified. Detached processes can outlive the group. Next up is installed-package and OpenJarvis integration testing.

Changed files include `README.md`, `src/jarvis_hub/cli.py`, `src/jarvis_hub/delegate.py`, `src/jarvis_hub/dispatch.py`, `tests/test_dispatch.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 6 completed — verify the installed wheel and OpenJarvis end to end

[Implementation 2e7233f](https://github.com/Gaushik2008/Ecosystem/commit/2e7233f00e5232033da7efc9c35af336829862fe)

Added repeatable smoke tests and chose version 0.2.0 for the new CLI and MCP features. Packaging reads the runtime version and uses SPDX license metadata. The wheel installed cleanly into an empty Python 3.10 environment. The command, pip check, runner assets, feedback, config and MCP checks passed. No package release was published.

Python 3.10 passed 94 tests. OpenJarvis checkout 521e7d75 on Python 3.12 passed MCP initialization, tool discovery and delegation, jarvis ask, jarvis serve, status, repeated up, classifier and down using a deterministic loopback model and isolated home. This verifies the integration, not inference quality. FCC model service, the Freebuff SDK and DO.IT GUI remain outside that check. Next up is Freebuff runner verification and dependency reproducibility.

Changed files include `README.md`, `pyproject.toml`, `src/jarvis_hub/__init__.py`, `scripts/check_install.py`, `scripts/verify_openjarvis.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 7 completed — handle Freebuff SDK results and lock optional dependencies

[Implementation 96b60ba](https://github.com/Gaushik2008/Ecosystem/commit/96b60bae1994fc480db4fc7829f570ebdd02be98)

Pinned @codebuff/sdk 0.10.7 and added a lockfile. The bridge uses final SDK results, reports failures even after partial text, limits agent steps to 20 and removes the key from the process environment before SDK import. The wheel includes bridge sources and manifests and excludes installed node_modules.

Python 3.10 passed 94 tests and Node 22 passed six offline adapter tests. A clean, offline npm ci --ignore-scripts installed 41 packages from the cache and the real SDK import and run method checks passed. A fresh wheel installed successfully. No live account or billing was used. SDK output behavior was exercised with fixtures. Next up is consistent readiness detection and service diagnostics.

Changed files include `README.md`, `pyproject.toml`, `scripts/check_install.py`, `src/jarvis_hub/dispatch.py`, `src/jarvis_hub/doctor.py`, `src/jarvis_hub/profiles.py`, `src/jarvis_hub/runners/freebuff/index.mjs`, `src/jarvis_hub/runners/freebuff/run.mjs`, `src/jarvis_hub/runners/freebuff/package.json`, `src/jarvis_hub/runners/freebuff/package-lock.json`, `tests/freebuff.test.mjs`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 8 completed — unify local service probes and expose structured diagnostics

[Implementation ce6477e](https://github.com/Gaushik2008/Ecosystem/commit/ce6477e8e71df0dc734e4fcaddc44398d325c1b0)

Doctor, routing and stack lifecycle now share loopback probes honoring stack.json. The FCC probe matches its installed launcher's /health check and falls back to the previous endpoint on a default-path 404. The router also checks for Claude itself. Health checks ignore redirects and proxy configuration. Only loopback health URLs without credentials, queries or fragments are accepted. Added doctor/up/status/down --json, status --strict, feedback diagnostics and DO.IT status from saved state.

Python 3.10 passed 103 tests. Nine added checks cover overrides, service readiness, credential-free diagnostics and JSON. Reachability alone does not verify model quality or user accounts. Next up is routing accuracy and hand-off consistency.

Changed files include `README.md`, `config/stack.json.example`, `src/jarvis_hub/classifier.py`, `src/jarvis_hub/cli.py`, `src/jarvis_hub/delegate.py`, `src/jarvis_hub/dispatch.py`, `src/jarvis_hub/doctor.py`, `src/jarvis_hub/http_client.py`, `src/jarvis_hub/router.py`, `src/jarvis_hub/stack.py`, `tests/test_diagnostics.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 9 completed — distinguish app development from desktop actions in offline routing

[Implementation 82ec227](https://github.com/Gaushik2008/Ecosystem/commit/82ec2278a99031670d0faeabf6802123bf964b3d)

Refined keyword matching for app creation, desktop controls, questions, code reviews and timers. Mixed requests retain both coding and desktop signals. Explicit privacy phrases now include plural terms, common punctuation and .env references. The optional model test now exercises a genuinely ambiguous app request.

Python 3.10 passed 108 tests. Four of the new cases failed before the change. A separate 13-prompt comparison confirmed the intended winners with equal availability. These heuristics still depend on wording and cannot guarantee privacy. Next up is structured hand-offs and accurate handling of different MCP clients.

Changed files include `README.md`, `src/jarvis_hub/router.py`, `tests/test_classifier.py`, `tests/test_router.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 10 completed — provide structured hand-offs and recognize the active MCP client

[Implementation 3dfcf05](https://github.com/Gaushik2008/Ecosystem/commit/3dfcf05cf7dcb98dd96cb018c3a3c6671192112b)

Added plan and delegate JSON, structured MCP results, and offline classification options to both recommendation tools. In-process decisions use the initialized client name instead of assuming every chat runs in OpenJarvis. Proposals reject missing launch directories and distinguish unavailable, manual and sensitive cases. Client names affect suggestions only. Launch authorization is unchanged.

Python 3.10 passed 114 tests. All six new cases failed before implementation. A fresh wheel smoke test passed and the installed OpenJarvis client consumed the structured in-process decision. Its CLI, service lifecycle and loopback classification also passed. Plans can contain task text. The next phase addresses configuration validation and service startup consistency.

Changed files include `README.md`, `scripts/verify_openjarvis.py`, `src/jarvis_hub/cli.py`, `src/jarvis_hub/delegate.py`, `src/jarvis_hub/dispatch.py`, `src/jarvis_hub/mcp_server.py`, `src/jarvis_hub/router.py`, `tests/test_handoffs.py`, `tests/test_mcp.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 11 completed — validate stack configuration and preview startup offline

[Implementation c64f8e2](https://github.com/Gaushik2008/Ecosystem/commit/c64f8e2d300532470d46cef2f0f4910e79eacce0)

Added up --dry-run with optional JSON, consistent resolution of relative executables and validation for stack.json. Invalid selected entries now stop up or status with exit code 2. Doctor reports invalid field names without echoing values. Independent valid entries remain usable with --only and down still reads saved state. Empty --only no longer selects every service.

Python 3.10 passed 127 tests including 13 new cases. A local dry run resolved FCC, the sibling OpenJarvis environment and DesktopAssistant without starting them. Preview checks local paths only. It displays command arguments, so keep secrets out of argv. Next up is an isolated installed FCC service check and cross-service verification.

Changed files include `README.md`, `src/jarvis_hub/cli.py`, `src/jarvis_hub/doctor.py`, `src/jarvis_hub/stack.py`, `tests/test_startup.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.
## Phase 12 completed — verify FCC service startup with isolated configuration

[Implementation 0f3c308](https://github.com/Gaushik2008/Ecosystem/commit/0f3c30867cd7dc3e83f061cc1b00826339297096)

The stack launcher now binds its default FCC and OpenJarvis services explicitly to loopback addresses. FCC routing uses the configured health port. Added a Linux FCC integration check using a temporary home and a free loopback port. It checks startup, health, duplicate starts, routing, the native client version command, and shutdown without sending a model prompt.

Python 3.10 passed 130 tests. The installed FCC 6.19.39 passed all six integration checks. No provider call or account configuration was used. Next up is final packaging, integration regression and documentation review.

Changed files include `README.md`, `config/stack.json.example`, `src/jarvis_hub/dispatch.py`, `src/jarvis_hub/stack.py`, `tests/test_startup.py`, `scripts/verify_fcc.py`. This checkpoint updates `DEVELOPMENT_STATUS.md`.

## Phase 13 completed — final integration and installation review

No implementation change was needed after phase 12. A fresh wheel installed and passed the disposable installation, dependency, asset, CLI, feedback and MCP smoke checks. The installed OpenJarvis client, CLI, server lifecycle and classifier passed again with an isolated local model fixture. All six offline Node adapter tests passed. The full Python suite remains green at 130 tests.

The final startup preview resolved FCC and DesktopAssistant. It reported the OpenJarvis executable missing because this preview shell did not include the sibling OpenJarvis virtual environment on PATH. The phase 12 integration check included that environment and passed. No real model inference, paid service, API key or GUI action was used. FCC passed its isolated service check in phase 12. Freebuff account execution and DO.IT GUI startup remain unverified.

Current installation instructions and repeatable checks are in README.md. Suggested future work is testing the Freebuff app's MCP configuration, a live account result if an account is available, and cross-platform Windows/macOS process handling. The working tree was clean at final review.

## Autonomous PR mission — Phase 0 baseline

Working branch: `codex/ecosystem-autonomous-20261212`, based on `origin/main` at `eebb9c9`. Main is unchanged. The initial Python 3.10.12 baseline passed 130 tests. No CI workflow or engineering audit docs existed in the base checkout.

## Phase 1 — foreground task ledger (implementation on feature branch)

Added an atomic, versioned ledger for CLI `run` with awaiting approval, approved, running and terminal outcomes. It binds state transitions to task/platform/argv/directory while keeping those values out of storage. CLI `tasks list` and `tasks show` inspect safe records. Inspection marks unlocked active records interrupted and never retries them; OS locks preserve a live foreground run.

Evidence: task tests 13 passed; full suite 143 passed on Python 3.10.12. Node adapter tests passed 6/6. Compilation and fresh wheel install checks passed. Modified `src/jarvis_hub/tasks.py`, `src/jarvis_hub/cli.py`, `tests/test_tasks.py` and engineering docs. Existing confirmation and MCP environment opt-in remain in place. This is foreground history, not persistent supervision or post-exit cancellation. The branch is pushed and PR #1 is open.


## Phase 2 — strengthen approval binding and concurrency evidence

Replaced the plain task-parameter hash with a per-process keyed HMAC over a random nonce and approved parameters. This prevents offline prompt guessing from the ledger. Added concurrent-writer and digest uniqueness tests.

Verification: Python suite 142 passed, including 12 task-ledger tests. Node adapter 6 passed. `compileall` passed. The recorded base commit is `eebb9c9`. This phase remains on `codex/ecosystem-autonomous-20261212` and is part of PR #1.

## Phase 3 — stabilize CI feedback coverage

The initial remote matrix exposed a test that implicitly depended on the CI host detecting Freebuff. The recommendation correctly excludes unavailable platforms from feedback scoring; the test now injects deterministic availability for its MCP assertion. Focused feedback tests passed 5/5 and the complete Python suite passed 142/142; Node passed 6/6. Commit `fe5e335` is pushed. Follow-up CI at `f21ead1` passed Python 3.10, 3.11, 3.12 and Node. No product behavior changed.

## Phase 4 — truthful concurrent task recovery

Task runs now hold an OS lock from approval through completion. Listing history from another process leaves a live task in `running`; an unlocked active record is marked interrupted after a restart and is never replayed. Added regression coverage for live-run inspection. The full suite passed 143 tests, Node passed 6, wheel/install smoke passed, and compileall/diff checks passed. Commit `b58e81b` is pushed; remote CI passed all four Python 3.10–3.12 and Node jobs. No stored PID or task input was added.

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

## Engine Phase 2 follow-up — foreground cancellation and process cleanup

The owner can now observe a cancellation marker and stop its own process group.
`tasks cancel ID` requests cancellation for foreground and background history.
Approval and per-step consent remain required. Timeout cleanup keeps the group
leader unreaped until inherited output pipes close, then terminates descendants.
Cancelled in-flight workflow steps require review before retry. Full pytest
passed 198 tests, Node passed six, and compileall plus diff checks passed.

## Phase II delivery checkpoint — `d02ee23`

Stacked PR #2 targets PR #1. Remote CI passed Python 3.10–3.12, Node 22 and
Windows/macOS checkpoint tests. Fresh wheel installation, OpenJarvis fixture
integration, FCC isolated integration and four separate-process supervisor
scenarios passed. The work remains unmerged pending PR #1 and review. Background
execution currently supports OpenJarvis on POSIX only.

## Phase III review fix — preserve worker process identity

Review found that a provider launcher could exit while a child in its process
group continued running. The worker now observes launcher exit without reaping
it, terminates the entire group, then collects the leader. A disposable
launcher-plus-descendant regression test passes. The fresh suite passes 199
Python tests and six Node tests.

## Phase III checkpoint — opt-in durable queue recovery

PR #3 was merged to `main` as
`19100d91c6836e263e2188c3a485c03e845dbe09` after all six CI jobs passed.
The next increment adds `tasks submit --persist-payload` for approved,
non-sensitive OpenJarvis work. Without the flag, prompts stay in memory and
queued work is blocked on restart as before. With it, the prompt and directory
are retained in a private file only while queued or running; a queued task may
resume after a restart, while an active task is always interrupted and never
replayed. Terminal payloads are erased. A disposable process-restart test
verifies recovery, default no-replay behavior and cleanup. The focused
supervisor suite passed 12 tests. PR #4 subsequently merged as
`a13ebe451f6d6268b8abc8b51fe8ebc5bd3e34a4` after CI completed.

Verification complete: the focused supervisor suite passed 12 tests, all 202
Python tests passed, all six Node adapter tests passed, and compileall,
`git diff --check`, wheel build and installation smoke passed. Work remains
committed and pushed through `e38e1b6d11d153c03708e39cf378de010536a673` on
`codex/ecosystem-durable-queue-v03` and submitted in PR #4. Durable payloads are
local plaintext readable by the current OS account, retained only until
terminal task state. The payload file must be private, regular, and owned by
the current user.

## Phase III checkpoint — read-only workflow status over MCP

PR #4 merged to `main` as `a13ebe451f6d6268b8abc8b51fe8ebc5bd3e34a4`. The next
increment adds `workflow_list` and `workflow_status` MCP tools. They return
authenticated workflow metadata, omit bindings and prompts, reject unexpected
arguments, and do not launch agents. Stale active state is observed through the
existing owner lock and reported in a response copy without writing recovery
changes. Focused MCP/checkpoint tests passed 27; full Python tests passed 204,
Node tests passed six, and compileall/diff checks passed. Fresh wheel build and
installation smoke passed. FCC integration passed in an isolated environment
without model inference. OpenJarvis live integration is unverified because
`jarvis` is not installed. PR #5 subsequently merged as
`3b856458461273ef116ecdcece2d70b1df9482ef`. Commit
`f64b0060204f20a5a44c8dab22e54a07fef6bb47`
plus checkpoint documentation is pushed on `codex/ecosystem-mcp-workflow-status`;
PR #5 CI run `49082558892` passed all six jobs on head
`aec6ca8a3ef72933bedba3671ed46497f01b861c` before merge.

## Phase III checkpoint — MCP task discovery

PR #5 is merged as `3b856458461273ef116ecdcece2d70b1df9482ef`. The current
branch adds read-only `task_list`, returning foreground/background task records
without writing recovery state or including approval digests. Focused MCP/task
tests passed 43; full Python suite passed 206, Node passed six, compile and
package-install checks passed. Live OpenJarvis remains unverified because the
`jarvis` executable is absent. Commit
`03a479749cafe14f27376ac487f1f3abfbd5af7a` is pushed on
`codex/ecosystem-mcp-task-list`; PR #6 targets main. CI run `49088270349`
passed all six jobs on head `91823045121cbe42402c84e3e00b1b097c15063a`.

## Phase III queue scheduling — priority and history migration

Added an optional 0–9 priority to approved background task submissions. The
scheduler dispatches higher-priority queued work first and preserves submission
order for ties. History format v2 stores priority; v1 history and older durable
payload requests migrate with priority 0. Priority affects dispatch order only
and grants no additional execution authority. Focused supervisor tests pass
(15); full Python suite passed 209 tests, Node passed six, compileall and diff
checks passed, and the built wheel passed isolated installation verification.
PR #7 targets `main`; GitHub Actions runs `49089312927` and `49089332353`
passed all configured jobs including Python 3.10–3.12, Node and portable
checkpoint jobs on Windows/macOS. Main now includes PR #7 as
`44897cd1f44cfd60495fd50dea9e93e42173282b`; post-merge main CI run
`49089641689` passed.

## Durable payload schema versioning follow-up

Review found that the priority-bearing payload had changed shape while the
payload envelope still identified itself as version 1. Payload writes now use
version 2; readers accept version 1 only with the legacy shape (migrating its
priority to 0) and version 2 only with the priority field. Invalid mixed shapes
are preserved and rejected. Focused supervisor tests pass 17; full Python suite
passes 211 and Node passes six. Compileall, wheel build, isolated wheel
installation and diff checks pass. PR #8 merged as
`6c0b45952f0d103916bae12e16c2a0cb49d35f22`; CI runs `49090106589` and
`49090128832` and post-merge main run `49090313865` passed.

## Workflow cancellation propagation

`workflows cancel ID` now requests cancellation of the active foreground task
recorded in the authenticated checkpoint, after releasing the workflow ledger
lock. This lets the owning runner perform its normal process-group cleanup and
avoids PID signaling. A separate CLI integration test runs a disposable
provider process, cancels its workflow from a second CLI, and verifies both task
and workflow end in `cancelled`. Focused checkpoint/supervisor tests pass 27;
the full Python suite passes 213. Node, compile, wheel/install, and CI runs
`49090744851` and `49090759955` passed across Python 3.10–3.12 and Windows/macOS
checkpoint jobs. PR #9 merged as `65a0e1af96db85e482754ca621b7a8dd3a5f4edf`;
post-merge main CI `49090892316` passed.

## Workflow watch

Added `workflows watch ID`, which streams only authenticated workflow metadata
when it changes and exits at a terminal state. It uses the non-mutating status
reader, so watching does not perform recovery writes or launch/cancel tasks.
Focused checkpoint tests pass 10; the full Python suite passes 214, Node passes
six, compileall and diff checks pass, and the built wheel passes fresh install
smoke. PR #10 CI runs `49091200377` and `49091396324` passed Python 3.10–3.12,
Node, and Windows/macOS checkpoint jobs. Main includes PR #10 as
`616f0bfd55b6c6effafa77cee8ff1f740c6a25cf`; main CI run `49091521189` passed.

## Dependency-aware workflow execution

The CLI now accepts validated 1-based edges with repeated `--depends-on
STEP=PREREQUISITES`, schedules ready steps in stable topological order, and
persists the original input-order graph in authenticated checkpoints. Resume
rejects a changed graph. Existing workflows remain linear by default. Steps run
serially with individual approval because they share a workspace. Focused
workflow/checkpoint tests pass 28; the full Python suite passes 220. One initial
failure was an MCP checkpoint fixture missing the new dependency field; the
fixture was corrected and the full rerun passed. Node adapter (6), compileall,
diff checks, wheel build and isolated wheel installation pass. A local DAG
preview confirms version 1 JSON includes `execution_order` and dependency
edges; providers were unavailable so it remained a preview. PR #11 CI runs
`49092596126` and `49092613659` passed Python 3.10–3.12, Node and portable
checkpoint jobs on Windows/macOS.

PR #11 merged to main as `9a96eb274592e5028a05628040a55754b5f23854`.
Post-merge CI run `49093917691` passed. A post-merge review found that a DAG
could be marked succeeded when the highest input-numbered step completed
before its lower-numbered dependent. The checkpoint now requires every step
to succeed before the workflow is terminal. The regression is covered; the
220-test Python suite, six Node tests, compileall and diff checks pass. Wheel
verification passed and PR #12 merged as `d05d315bf1a09ae88e6a02cc0d2d52c43b37fbae` after all 10 CI checks passed in runs `49094353637` and `49094373799`.

PR #12 merged to main as `d05d315bf1a09ae88e6a02cc0d2d52c43b37fbae`. CI runs `49094353637` and `49094373799` passed all 10 checks. A follow-up validates authenticated checkpoint schema before recovery or lookup; malformed records with missing fields, invalid state types, or dependency cycles fail closed. Focused checkpoint tests pass 14; the full suite passes 223 Python tests and six Node tests. Compileall, diff checks, wheel build and isolated wheel installation pass. PR #13 merged as `8db8be5f51a897f24237235d356e3c1795512707` after runs `49094866640` and `49094871001` passed all 10 checks; post-merge main run `49095009926` passed.


Goal execution now connects supported deterministic software/research plans to the checkpointed foreground workflow. Every generated step retains the original goal; DAG dependencies are mapped to the workflow runner. Each actual provider launch keeps its own approval. Private local-only and manual desktop handoff plans are rejected for execution, and `JARVIS_HUB_ALLOW_RUN=1` remains required. Focused planner/workflow/checkpoint tests pass 50, including a five-step fixture execution and a check that raw goal text is absent from workflow storage. The full suite passes 227 Python tests; Node passes six. Compileall, diff checks, wheel build and isolated installation smoke pass. PR #14 merged as `c9d9ec86c593f2c5d77c21fccf872a120d5d23c1` after runs `49104339095` and `49104342045` passed all 10 checks; post-merge CI run `49104482513` passed.

The `goal execute` vertical slice is verified: 50 focused planner/workflow/checkpoint tests and 227 total Python tests pass; Node (6), compileall, diff check, and fresh wheel installation pass. A five-step deterministic fixture confirms dependency scheduling and individual approvals; private and handoff goals are refused and goal text is absent from workflow history. PR #14 merged as `c9d9ec86c593f2c5d77c21fccf872a120d5d23c1` after runs `49104339095` and `49104342045` passed all 10 checks; post-merge CI run `49104482513` passed.

Packaged `goal execute` help is included in `scripts/check_install.py`; a fresh wheel passed the updated isolated install smoke. The first assertion expected parent help text in subcommand help and failed; the check was corrected to validate the actual `--cwd` and `--json` options, and the rerun passed. Goal-execution PR #14 merge commit `c9d9ec86c593f2c5d77c21fccf872a120d5d23c1` passed CI runs `49104339095` and `49104342045` (10 checks). Main run `49104482513` passed.

Supervisor metadata history now rejects symlinked, non-regular, foreign-owned, or group/other-readable POSIX storage before parsing. Regression coverage verifies permissive mode and symlink rejection while preserving files; legacy migration fixtures are explicitly private. The terminal transition removes the durable prompt before writing terminal history. Focused supervisor suite passes 20; full Python suite passes 229 tests, Node passes six, compileall, diff checks, wheel build and isolated installation pass. Corrected PR #15 passed all 10 checks in runs `49105425668` and `49105429265`, then merged as `abd1fc1bb72c501e377c6f0346151bfc7883ba57`. Post-merge main CI `49105589847` passed.

Phase III latest integration: PR #15 merged to main at `abd1fc1bb72c501e377c6f0346151bfc7883ba57`; its corrected head passed all 10 checks in runs `49105425668` and `49105429265`. The prior run `49104941210` failed on a reproduced cross-file prompt-cleanup race, which is fixed and covered. Local verification is green at 229 Python tests, six Node tests, compileall, wheel installation smoke and diff check. Post-merge main CI `49105589847` passed.

## SQLite and provider execution

PRs #19–21 address sidecar races, transactional workflow migration, recovery
snapshots and first-open WAL contention. The [current checkpoint](docs/engineering/AUTONOMOUS_PROGRESS.md)
tracks subsequent implementation and integration. The registry and optional
CLI workflow policy are documented in docs/engineering. Live inference,
network isolation and production behavior remain unverified.

### Multi-agent artifact context (development branch)

PR #27 merge and post-merge CI run 49216342478 were verified green at
2a7cfa320f8158df9244c8bd98097006cf7a9ccc. The development branch adds schema 2
private SQLite artifact records, authenticated provenance, direct-dependency
scope, sensitive-content and workspace ownership checks, a 64 KiB transfer
limit, seven-day expiry, cleanup on workflow creation/pruning, and escaped JSON
context for approved dependent steps. PR #28 merged as
9c93cba36f3dbb1a4dd542deb34296dd4a995c5c; both PR runs and post-merge main CI
passed. This is POSIX-only and remains subject to language-model prompt
injection despite the untrusted-data boundary. See
docs/engineering/ARTIFACTS.md.

POSIX workspace lock descriptors are inherited by direct provider processes
launched through foreground and supervised paths. This keeps cooperating
launchers excluded if their immediate launcher is hard-killed, until the
provider exits. It cannot cover providers that close the descriptor or
detached descendants; see docs/engineering/WORKSPACE_LOCKS.md.

Version 3 CLI workflow policies now support explicitly listed headless provider
fallbacks after a classified pre-launch `provider_unavailable` result. The
reviewed fingerprint includes provider binaries and fallback environment
configuration. PR #30 merged at `2f6ab17`; both PR CI runs and post-merge main
CI run `49230399060` passed. See docs/engineering/POLICY.md and
config/failover-policy.json.example. Post-launch failures are not replayed.

### Independent review foundation (merged; integration pending)

PR #31 merged at `023a708` after all ten checks passed in both PR CI runs
`49250842485` and `49250885682`. Post-merge main CI run `49251206343` passed.
The implementation adds authenticated review request construction, a
Bubblewrap-based Linux read-only artifact sandbox, bounded subprocess output and
runtime, strict structured verdict parsing, and a deterministic fixture adapter
that executes the protocol in the sandbox and always returns inconclusive. It
does not enable model review: no registered provider meets the contract, and
provider credential/network interfaces are outside the restricted environment.
See docs/engineering/REVIEW_SANDBOX.md. Workflow/MCP policy integration and
durable review outcomes remain pending.

## 2026-12-23 hackathon readiness pass (update)

- Ecosystem: 747 passed, 10 skipped (browser tests); `jarvis-hub evaluate` 2080/2080.
- Added operating profiles, local AI commands, usage/cost ledger, Nebius streaming/tools/models/connect, `nebius_stream` dashboard mode, 1,080 memory operation scenarios.
- Live local model verified once: `qwen3.5:4b` reply "local ready" in 24.67 s, 50/217 tokens recorded.
- Live Nebius still blocked: no `NEBIUS_API_KEY` set.
- Wheel 0.3.0 built and installed in clean venv; DO.IT AppImage/deb built and `verify-linux-package.cjs` PASS; DO.IT 173 Node tests passed.
- Docs updated: see docs/VERIFICATION_REPORT.md and docs/HACKATHON_READINESS.md.
