# Autonomous development checkpoint

## Mission and baseline

Build verified, policy-controlled orchestration in small increments. Started on clean
main at 038d34450b9595b4a735fd2c6f2667167ef0c889. PR #19 fixed the transient
SQLite sidecar race from run 49119860711. [Main CI passed](https://github.com/Gaushik2008/Ecosystem/actions/runs/49158066238).
Baseline on Linux passed 245 Python and six Node tests, compileall, wheel build
and isolated installation after enabling loopback for fixture servers.

## Phase 1 · codex/storage-recovery

Changes in db.py, migrations.py, checkpoints.py and test_db.py cover atomic
legacy workflow import, consistent snapshots, first mutation, private file
creation, recovery history and legacy task symlinks. Focused database suite
passed 23 tests. Review foreground recovery in codex/task-recovery next.

## Integration order

1. Verify storage regressions and merge after CI. Run the checks in tests.yml.
2. Integrate the provider contract work from codex/provider-contracts.
3. Add exact approval scopes for serial workflows. Retain interactive defaults.
4. Revisit PR #18 before parallel execution. Review found premature terminal
   states with live workers, cancellation returning success, incomplete path
   conflict detection and worktree approval scope expansion. Keep it open.
5. Still pending are safe retry and failover, assisted planning, artifacts,
   verification, performance-aware routing, metrics, recovery and security
   review. Repeat packaging, CI and documentation for each increment.

No live inference or production verification. Existing POSIX supervisor supports
OpenJarvis only. DO.IT remains manual.

## Phase 1 follow-up · fix/sqlite-wal-contention

[PR #20](https://github.com/Gaushik2008/Ecosystem/pull/20) merged as a8144c8
after 10 passing checks and 256 local Python tests. The isolated wheel passed.
Installed FCC passed startup, health, routing, native version and shutdown with
disposable configuration and no inference. [Main run 49210322875](https://github.com/Gaushik2008/Ecosystem/actions/runs/49210322875)
then exposed concurrent first-open WAL contention on Python 3.10 and 3.12.
The last green main remains 038d344 until the follow-up passes.

In db.py only WAL setup retries a busy lock with a five-second retry deadline.
The test_db.py regressions cover transient contention, permanent errors and
exhaustion. A local stress run synchronized eight writers on each of 100 new
databases. Nine of 800 operations failed before the fix and zero failed after.
The focused database and concurrent-writer suite passed 26 tests. Next verify
the full suite and main CI, then integrate the provider registry and scoped
workflow approval from the isolated worktrees.

## Phases 2–3 · codex/provider-policy

PR #21 merged at 419d980 after ten green checks. Main run 49210893980 is
pending verification. Provider planning and readiness moved into providers.py.
Dispatch reports structured outcomes. Workflow, CLI and policy.py add explicit
scope approval for serial public OpenJarvis tasks. See PROVIDERS.md, POLICY.md,
tests/test_providers.py and tests/test_policy.py. Combined local suite passed
298 Python and six Node tests, compilation, wheel and isolated installation.
Next verify main CI and this branch, then integrate metrics and workspace
exclusion before enabling any parallel workflow scheduler. No new approval
mode applies to MCP, background tasks or resumes.

## Phase 10 slice · codex/observability

Main 433739441150ebacbd0e9dc7ce97750a6c4efb90 includes [PR #22](https://github.com/Gaushik2008/Ecosystem/pull/22).
[Main CI passed](https://github.com/Gaushik2008/Ecosystem/actions/runs/49211165563).
CLI metrics and MCP execution_metrics use a single read-only snapshot. See
metrics.py, tests/test_metrics.py and METRICS.md. Initial combined run exposed
a doctor renderer name collision. Aliased the metrics import and added an
installed CLI smoke. Next integrate POSIX workspace locks and policy-v2
parallel scheduling from codex/bounded-scheduler after their checks pass.

## Phase 4 · codex/posix-dag

Metrics PR #23 merged at cb0e49b after 303 Python tests, six Node tests and
ten CI checks. Main run 49211681400 started. New workspace.py and scheduler.py
coordinate POSIX launches across foreground dispatch and worker.py. Workflow,
checkpoints and policy add version 2 explicit directories, priority and bounded
DAG scheduling. The combined Linux suite passed 322 Python tests, including
tests/test_scheduler.py and tests/test_workspace.py. See POLICY.md and
WORKSPACE_LOCKS.md. No serial resume for parallel workflows. There are no
expiring leases or guaranteed orphan cleanup after a hard kill. PR #18 remains
open and should be reevaluated against this implementation before integration.
Next add safe pre-launch contention retries, scoped deliverable verification
and optional validated planning.

## Phase 5 slice · codex/contention-retries

[PR #24](https://github.com/Gaushik2008/Ecosystem/pull/24) merged as c7125a8
after ten checks. Main run 49211990624 started. Version 2 policy, scheduler,
CLI, tasks and metrics now support up to three randomized exponential retries
per step exclusively when the workspace was busy before process creation.
Tests cover successful acquisition, exhausted budget, revoked policy and refusal
to replay ambiguous failures. No provider fallback or timeout replay. Next
wire the trusted artifact checks into the same policy boundary and review
the optional assisted planner.

### Pre-launch recovery follow-up · codex/prelaunch-retries

Main c7125a8 passed run 49211990624. PR #25 run 49212112895 exposed a
supervisor restart race while a previous worker drained its process group.
The replacement now checks workspace ownership before claiming queued work.
Its worker still acquires the authoritative lock before launching. The new
durable queue regression and original restart case both passed locally.


## Phase 8 and 6 slices · codex/verified-planning

PR #25 merged as 5e5c5d771e89ffa0d0bcd8bed2dc44047d424979. Main CI run
49212682896 passed. The artifact verification and assisted planning commits
are local on codex/verified-planning. Verification checks one operator-specified
relative artifact under the POSIX workspace lock, records bounded digest and
size evidence, and fails task completion if the check fails. Assisted goal
planning is a CLI preview using a configured loopback endpoint. The strict
parser rejects malformed or unsafe suggestions and every accepted step remains
review_only. No model plan can enter goal execution.

Linux full suite passed 423 tests, Node passed 6, compileall, wheel build,
isolated install check and diff check passed. No live model inference was run.
Next run GitHub checks for this branch. Routing reliability aggregation is
implemented and tests pass in codex/reliability-routing, but is not yet integrated
into this branch. Multi-agent artifact transfer, reviewer verification,
provider fallback and crash-safe orphan leases remain incomplete.

## Phase 9 slice · codex/reliability-routing-v2

PR #26 merged as 77bdaaf. Its two CI runs 49215284419 and 49215291494 passed.
The current branch adds opt-in `recommend --use-history`, based on retained,
classified task outcomes. A minimum of three outcomes and a five point maximum
limit influence. Sensitive requests and unavailable providers skip adjustment.
Read-only metrics include measurable duration, retry count, and verification
rate. No cost or resource usage is estimated. The full Linux suite passed 429
Python tests, six Node tests, compileall, and diff checks. Next run packaging,
push this branch, open a PR, and monitor CI. Assisted replanning, context/artifact
sharing between agents, provider failover, automatic reviewers, and orphan
process containment remain open objectives.

## Next autonomous phase · confirmed integration

Verified origin/main at 2a7cfa320f8158df9244c8bd98097006cf7a9ccc. PR #27 is
merged and post-merge run 49216342478 passed. PR #26 and its CI are reflected
in main. Working branch codex/context-artifacts is based on origin/main. The
checkout had a pre-existing checkpoint edit; it was retained while continuing.

Next implement Phase A as a small persistent artifact registry. Store artifact
provenance, digest, size and workflow/producer identity in SQLite. Authenticate
references with the existing workflow approval binding, and enforce producer
step dependency before access. Reuse expected-artifact verification and POSIX
workspace locks. Add retention cleanup tied to workflow pruning. Do not copy
arbitrary provider output into prompts without explicit dependency-scoped
reference and bounded untrusted-data framing. Phases B–D remain pending. Existing
limitations include POSIX-only workspace locking and possible orphan provider
processes after a hard kill.

### Phase A implementation update · codex/context-artifacts

PR #27 and post-merge run 49216342478 verified green at
2a7cfa320f8158df9244c8bd98097006cf7a9ccc. Implementation adds schema v2
`workflow_artifacts`, with private SQLite payloads, SHA-256, an HMAC binding
workflow/producer/consumer/provider identity, 64 KiB maximum size and seven-day
expiry. Only verified UTF-8 output can be shared with direct dependent steps;
producer and consumer sensitivity checks, credential-like content checks,
current-user workspace/file ownership, symlink-safe reads, hash revalidation,
and JSON escaped untrusted-data framing are enforced. Expired rows are cleaned
when creating a workflow; workflow pruning cascades artifact removal. This
does not guarantee that a model will ignore all malicious artifact content.

Files changed: db.py, verification.py, new artifacts.py, workflow.py,
scheduler.py, test_artifacts.py, test_policy.py, test_metrics.py,
test_reliability.py, ARTIFACTS.md, architecture, README, DEVELOPMENT_STATUS
and this checkpoint. Final local verification passed: 442 Python tests, six
Node tests, compileall, wheel build, isolated wheel installation checks and
diff check. Two existing future-schema test fixtures were updated to change
only the latest version row after schema v2 made version uniqueness relevant.
A focused run caught the initial token-MAC comparison error; it was fixed and
covered. PR #28 merged and CI verified, as recorded below. Next: finish the
crash-safe process work and assess bounded failover and verification agents.

Phase A was committed as bd71f7742374b559499baf1a190970093cacec7b and merged
by PR #28 at 9c93cba36f3dbb1a4dd542deb34296dd4a995c5c. Both PR runs
49221221472 and 49221227921 passed all 10 checks. Post-merge main CI
49221426204 passed. Latest main is 9c93cba.

### Phase D implementation update · codex/inherited-workspace-locks

POSIX workspace lock descriptors now pass into foreground provider processes
and supervised worker provider processes. A launcher hard kill therefore
leaves the lock held while the direct provider still has its inherited file
descriptors. Tests hard-kill each launcher and confirm a competing launch is
blocked until the disposable provider group exits. Focused workspace,
supervisor and artifact suite passed 42 tests before the new hard-kill tests;
workspace tests including both hard-kill cases pass 11. Full regression and
cross-platform CI remain pending. This cannot guarantee containment if a
provider closes inherited descriptors or detaches descendants.

Phase D local verification passed: 444 Python tests, six Node tests, compileall,
wheel build, isolated wheel installation smoke and diff check. The post-merge
main run for Phase A, 49221426204, completed successfully. Phase D is committed
as d9a0483 and published in [PR #29](https://github.com/Gaushik2008/Ecosystem/pull/29).
Both CI runs 49222182597 and 49222187641 passed all 10 checks, including the
Windows and macOS checkpoint jobs. PR #29 merged as
9947b107858e93ee510abd25c26cf7840546920a; post-merge main CI 49222632809 passed.

### Phase B implementation update · codex/policy-failover

Version 3 workflow policies now require an explicit fallback provider allowlist
and positive retry budget. The approval fingerprint binds provider plans,
executable identities and fallback environment configuration. Only a
`provider_unavailable` result known to precede process creation can trigger a
fallback; policy capability/sensitivity checks, provider availability,
cancellation, remaining deadline and durable failover events apply. Post-launch
failure classes are never replayed. The final task provider is recorded for
routing metrics. The feature currently supports compatible headless providers;
the existing policy preview still requires an installed primary, so scope
changes between preview and execute require a fresh approval.

Verification: full Python suite 450 passed; Node suite 6 passed; compileall,
wheel build, isolated wheel installation checks and diff check passed. Commit
`ce51fad` was merged as PR #30 at `2f6ab17ed025c04998232e39fb6bd85ccc09dc9b`.
Both PR test runs 49230148919 and 49230155964 passed all ten required checks;
post-merge main run [49230399060](https://github.com/Gaushik2008/Ecosystem/actions/runs/49230399060)
passed. Current work branch `codex/independent-review` is based on origin/main
at that commit. The checkout's local `main` is left untouched because it was
already divergent (two local commits and nine commits behind origin/main).

### Phase C assessment · independent verification agents

No reviewer agent was added. The provider registry and dispatch layer expose
ordinary foreground execution, not a read-only or sandboxed review capability.
A reviewer prompt cannot enforce filesystem read-only behavior, and accepting
its untrusted verdict as authority would not be a safe independent verification
boundary. Deterministic artifact verification remains available and required
when an expected artifact is configured. Next exact action: define and verify a
read-only provider execution boundary (including workspace and network access)
before adding reviewer verdicts or allowing them to gate completion. Do not treat
provider success as independently verified when no deterministic check ran.

### Phase C security foundation · codex/review-sandbox

Recovered local checkpoint commit `6574b9a` on a new branch based on verified
origin/main `2f6ab17ed025c04998232e39fb6bd85ccc09dc9b`; the divergent local
`main` remains untouched. Post-merge main CI `49230399060` is green. No provider
adapter exposes review capabilities, so model review remains fail-closed and
cannot affect workflow completion.

Added `review.py` to construct bounded requests from authenticated direct-
dependency artifacts, re-resolve them before staging, verify provenance and
hashes, keep artifact references local, and parse strict identity/hash-bound
verdict JSON with exact artifact quote evidence. The Linux runner uses sealed
memory-backed input files mounted read-only by descriptor, Bubblewrap user/PID/
network/IPC/UTS namespaces, cleared environments, read-only runtime mounts,
resource limits and bounded output/time. Host probes and regression tests
verified hidden workspace/Git/home paths and credentials, blocked host loopback,
read-only staged artifacts, sealed inputs, timeout/output limits and unsupported
platform behavior. No workflow/MCP stage or durable verdict persistence exists.

Verification on this Linux host: focused review/provider/artifact/verification
suite 87 passed; full Python suite 469 passed; Freebuff Node suite six passed;
compileall and `git diff --check` passed; wheel build and isolated install smoke
passed. The focused sandbox suite passed all 19 tests without skips. Eight
disposable sandbox startup probes measured median 12.13 ms and mean 12.06 ms.
No provider/model execution was attempted. The PR merged; post-merge main CI
`49251206343` passed.
Docker daemon access is unavailable. Windows/macOS fail closed; Linux without
working Bubblewrap namespaces, `prlimit` or sealed memfd also fails closed.

PR #31 was merged as `023a708686b461b049cc267cc9e1edba1ca6b180` after both PR
test runs `49250842485` and `49250885682` passed all 10 checks, including Python
3.10–3.12 and Windows/macOS jobs. Post-merge main CI `49251206343` passed.
The local divergent `main` remains untouched; origin/main is now at the merge
commit. PR #32 recorded this state and its post-merge CI run `49251852980`
passed. The next Phase C action is to implement a compatible provider adapter
before policy-bound workflow integration and persisted review evidence. Do not
claim Phase C complete.

### Phase C continuation · deterministic sandbox fixture

Started from fetched origin/main `d213fd7dfefdc757842feb8391e6f13a84910f05`
on `codex/sandbox-fixture-review`; the divergent local `main` remains untouched.
Current feasibility probe reports OpenJarvis, Claude Code through FCC, and
Freebuff unavailable in this environment; DO.IT is handoff-only. None of their
current adapters enforces the no-network, no-credential, restricted-filesystem
review contract. No live provider is enabled.

The new `run_fixture_review()` reauthenticates/stages the request and runs a
fixed standard-library Python fixture (`-I -S`) through the existing Bubblewrap
runner. The fixture only exercises request transport, artifact digests and
verdict validation; it always returns `inconclusive`. Timeout, output overflow,
invalid verdict and sandbox failures return `unavailable`. It is explicitly not
AI review and cannot gate workflow completion.

Focused reviewer tests pass 26 cases on the Linux host, including the sandboxed
fixture, real timeout/output overflow, malformed and mismatched verdicts, host
filesystem/credential isolation, read-only inputs, network denial, and
unsupported providers. Final verification passed: full Python suite 476,
Freebuff Node suite six, compileall, wheel build and isolated installation
smoke, and `git diff --check`. Next: commit, push and open one focused PR, then
verify CI and post-merge main. The fixture is not AI review; keep provider and
workflow completion integration disabled until a real adapter satisfies the
documented sandbox contract.

### Direct main mission · 19 December 2026

Fetched origin/main `05410611b7aa3672a3f39c84560cb9da640690ab` (PR #36 merged;
PR #34 merged; every remote branch 0 commits ahead of main). GitHub Actions
was disabled at repository level (`enabled=false`), which explains missing
runs and a queued dispatch from 18 December. Actions was enabled through the
GitHub API so PR and main checks can run; hosted results are recorded after
this checkpoint.

PR #35 head `ad46120` is already an ancestor of main. Its content was integrated
through PR #36; its base branch remains `codex/sandbox-fixture-review`. No
force push, branch deletion or history rewrite was used.

Focused P1 improvements on `codex/daily-reliability-main`:

- Live overview now includes the current Git branch, explicit running, queued,
  completed, failed and stopped task buckets, workflow buckets, approval count,
  verification passed/failed counts, review-evidence count and recent activity.
  All values come from live probes, SQLite records or read-only files.
- Provider readiness no longer labels FCC `ready` from proxy health alone. It is
  `reachable (unverified)` until a real inference run confirms model and runtime
  compatibility. `/doctor` adds the same warning.
- Automated Freebuff reports `degraded` when Node.js is older than 18 with a
  version-specific message; `/doctor` reports the detected Node version.
- Model ids are validated before saving. Unsupported characters such as the
  `[1m]` suffix in `qwen:free[1m]` return a clear error.
- Provider probes use a bounded in-process cache (default 5 seconds) to avoid
  duplicate live probes in one command.
- README and integration docs document pip/uv install, launcher install, backup,
  uninstall and the readiness labels.

Local verification on this Linux host: full Python suite **512 passed**, Node 22
adapter tests **6/6 passed** (Node 12 lacks `--test`), `compileall`, wheel build
and isolated `scripts/check_install.py` smoke passed, `git diff --check` clean.
Live overview produced real workspace, Git branch, provider, model and count
rows. Hosted GitHub Actions: both PR runs passed all 10 checks (Python 3.10–3.12,
node-adapter, portable Windows and macOS checkpoints): pull_request run
[50415475410](https://github.com/Gaushik2008/Ecosystem/actions/runs/50415475410)
and push run
[50415469502](https://github.com/Gaushik2008/Ecosystem/actions/runs/50415469502).

## Unified platform checkpoint — dashboard and companion API

Base: GitHub main `41bd756`; PR #38 remains a separate draft Omega
experiment. All other 26 non-main historical branch heads are ancestors of
main. [Architecture audit](UNIFIED_PLATFORM_AUDIT.md) records provider
boundaries, risks and revised phases.

Delivered on a dedicated integration branch: authenticated local graphical
dashboard, bounded ephemeral sessions, tool-free local Ollama streaming
through a protocol fixture, deterministic review-only planning, metadata
views and validated selection; versioned API and Python/Node native companion
clients. Extended on a stacked branch with structured one-time task approvals,
task submission/cancellation, shared session/task state, SSE progress, task
and workflow status/logs/artifacts, provider/project/model endpoints and
health/diagnostics. Execution reuses the existing CLI foreground engine and
task ledger; no changes to OpenJarvis or DesktopAssistant. Native terminal
launcher is preserved, with explicit `jarvis dashboard` subcommand.

Baseline cloud suite: 492 passed, 7 skipped, 9 failed and 4 errors from
sandbox/supervisor permission restrictions. Full post-change run before the
last two targeted tests: 512 passed, 8 skipped, same 9 failed and 4 errors.
Focused dashboard + existing launcher suite including the two later cases:
37 passed. Nine Node tests, compile, JS syntax, wheel build and isolated
installation passed. Actual browser could not start in this restricted host
(the Chromium binary is missing); a dedicated opt-in browser test is configured
in hosted CI. Live Ollama/FCC/Freebuff, full DO.IT voice IPC flow, source
evidence and durable conversation memory remain unverified or unimplemented;
scoped dashboard executions and shared task/conversation state are now
delivered and covered by deterministic fixture tests. See [API guide](DASHBOARD_API.md).

## 2026-12-20 continuous directive session

- Verified baseline: 616 passed, 0 skipped (with node 22 PATH and ECOSYSTEM_BROWSER_TEST=1; chromium installed).
- Investigated earlier "2 skipped": caused by default Node v12 and missing playwright chromium; not a regression.
- OpenJarvis allowed_dirs verified adversarially: file_read/write outside, symlink traversal, ../ traversal all denied.
- Noted: OpenJarvis allowed_dirs is application-level enforcement, not OS sandboxing. Codex uses OS sandbox (workspace-write).
- P4 memory: added dedup on save, find_duplicates, consolidate, find_conflicts, extract_memories (opt-in), filter_for_disclosure, temporary_session_id, expanded sensitive patterns, hybrid temporal ranking, new categories (goal, task_outcome).
- Commit: e8e0536.
- DesktopAssistant baseline: 404 passed.

## 2026-12-20 second session

- Added unified memory API endpoints: search, consolidate, export, conflicts, extract.
- Added companion client methods in Ecosystem runner and DesktopAssistant client.
- Added evaluation harness with 1000 distinct scenarios and reporting (tests/test_evaluation.py).
- Full suite: 615 passed, 4 skipped (without browser env); 618 expected with browser env.
- Commits: f0c7018, 5011a83, 9174b3c.
