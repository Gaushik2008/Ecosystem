# Architecture overview

`cli.py` and `mcp_server.py` are entry points. `router.py` combines offline analysis, optional guarded classifier calls, platform profiles, readiness probes, and local aggregate feedback. `delegate.py` creates read-only decisions. `dispatch.py` builds argv-based plans and owns bounded subprocess execution. `stack.py` starts and stops configured local services using atomic state and process identity checks. `storage.py` provides local JSON replacement and writer locks. The Freebuff adapter is optional Node code with a locked SDK dependency.

The new `tasks.py` ledger wraps only the synchronous CLI `run` flow. The CLI creates an awaiting-approval record, requires the existing confirmation, transitions through approved/running, then stores a terminal state and exit status. While active, a run holds a per-task OS lock; inspection only recovers an unlocked active record as interrupted, so another live hub process cannot be mistaken for a restart. Nothing is resumed automatically. MCP execution continues to use its existing confirmation plus environment opt-in.

The ledger records platform, timestamps, state, exit code, UUID and a process-keyed HMAC approval binding. It does not retain task text, paths, argv, output, or secrets.

`workflow.py` builds an ordered list of typed steps using `delegate.propose`.
Each step depends on its predecessor. Only the CLI's foreground runner can
dispatch a step, using the plan shown during approval. The runner records one
ledger entry per attempted launch. The overall plan lives in memory and leaves
no resumable authority on disk. Workflow preview does not create records.
Runner responses are JSON-quoted on stderr and never parsed as actions.
A later agent can still read files written by an earlier one. Review the
working directory before approving further work. The status code in history
is the hub outcome (0 or 1), not the underlying provider process code.

The POSIX background supervisor owns the in-memory queue and workers. Its
metadata history is atomic and bounded. Submission remains explicitly approved.
By default, request payloads live only in daemon memory. `--persist-payload`
adds a bounded, separate, access-restricted payload file for approved queued
work. At startup, only rows proven to remain in `queued` state may be reloaded;
running work is marked interrupted and payloads for terminal work are erased.
The worker revalidates provider readiness and the approval fingerprint before
launch. This permits recovery of work known never to have started without
promising exactly-once execution. A crash between history and payload writes
can leave an unstartable queued row, which fails closed as blocked.

MCP exposes `workflow_list` and `workflow_status` as read-only views of the
authenticated checkpoint ledger. They omit the HMAC binding and return only
metadata. For stale active workflows, the response probes the existing owner
lock and reports interruption in a copied response without persisting recovery
changes. `workflow_plan` remains preview-only.

MCP `task_list` returns separate foreground and background arrays. Foreground
records are read from the validated local ledger; the response strips the
approval digest and reports abandoned ownership from a copied snapshot.
Inspection does not write recovery transitions, and neither task nor workflow
status tools can execute or cancel work.

## Background queue priority

Background OpenJarvis submissions may select priority 0 through 9 (default 0).
The supervisor dispatches queued tasks by descending priority, then submission
time; stable ordering retains FIFO order for ties. Priority is scheduling
metadata only and grants no execution authority. Version 1 history and
pre-priority durable payloads normalize to priority 0 and are rewritten in
version 2. The durable payload envelope has its own version: version 1 accepts
only the legacy request shape, and version 2 requires priority explicitly.
Started work remains subject to the existing no-replay policy.

The CLI workflow cancellation path first records `cancelling` in the
authenticated checkpoint ledger, then releases that ledger lock before
requesting cancellation of the recorded active foreground task. The task owner
observes the private cancellation marker and cleans up only its owned process
group. This avoids nested checkpoint/task locks and does not signal a stored
PID.

`workflows watch ID` polls authenticated public checkpoint snapshots, emits
JSON Lines only when metadata changes, and stops when state is no longer
running/cancelling. It uses the same non-mutating owner observation as MCP
status and cannot control execution.

The foreground workflow CLI accepts 1-based dependency declarations. It
validates references and cycles, computes a stable topological order, and
executes ready steps serially. Checkpoints retain original step identities and
dependency edges, allowing resume to reject a changed graph. Serial execution
is deliberate while all steps share a workspace; every external launch still
uses the existing per-step approval path. Version 1 JSON reports preserve input
step order and include the scheduled 1-based IDs in `execution_order`.
Workflow success is recorded only when every persisted step has succeeded; the
highest input step ID may complete before another dependent step in a DAG.


Authenticated workflow checkpoint rows are checked against the bounded version 1 schema before recovery, display, or resume; malformed records fail closed.

`goal execute` translates the deterministic offline planner's supported
software/research template into the existing foreground workflow runner. It
maps named dependencies to stable step IDs and includes the original goal in
each generated step. Each launch still goes through provider readiness,
approval, task history and workflow checkpoints. Private and manual-handoff
plans are refused by the execution path; `goal plan` and MCP `workflow_plan`
remain preview-only.

The background supervisor validates `history.json` as an owned regular file in
an owned private directory before reading it. POSIX group/other permissions
and symlinks fail closed, matching the existing durable payload storage policy.

## Transactional execution and provider boundary

SQLite schema 2 stores execution metadata, durable queue payloads, workflow
dependencies and expiring dependency-scoped artifacts. A single write transaction covers terminal task state and payload
removal. Related workflow reads share a snapshot. Legacy workflow import uses
nested savepoints under one transaction including its import marker. Foreground
ownership is rechecked after lock acquisition.

Approved parallel workflow policies can name expected artifact paths. A
successfully verified UTF-8 output may be copied into private SQLite once per
direct consumer. The local workflow key authenticates artifact provenance;
reads recheck the dependency, producer state, expiry and content digest.
Sensitive task/content heuristics, current-user ownership checks, symlink-safe
path reads and a 64 KiB limit apply. Consumers receive escaped JSON data in an
untrusted context block. See [ARTIFACTS.md](ARTIFACTS.md).

[Provider adapters](PROVIDERS.md) own launch planning and availability checks.
The runner handles subprocesses and timing. The optional [workflow policy](POLICY.md)
checks complete step graphs before dispatch. Provider output never supplies
permissions or commands to that policy.

Independent review foundations live in `review.py`: requests reauthenticate
dependency-scoped artifact references, stage generated-name-only copies, and
validate bounded verdict JSON. `run_fixture_review` exercises this path in the
Linux Bubblewrap/`prlimit` sandbox and returns only `inconclusive`; it does not
assess correctness. The provider registry has no compatible review adapter, so
model review remains unavailable and no review participates in workflow
completion. See [REVIEW_SANDBOX.md](REVIEW_SANDBOX.md).

## Local graphical communication layer

`dashboard.py` serves an authenticated loopback-only browser UI and v1 API,
including SSE streams, artifact downloads and health/diagnostics.
`local_api.py` owns process-local structured one-time approvals, bounded run
results and thin adapters over existing tasks, workflows, artifacts,
preferences, providers and diagnostics. It launches foreground tasks by
calling the existing `cli._foreground` orchestration rather than duplicating
the engine. `dashboard_sessions.py` owns bounded in-memory conversation
sessions and linked task IDs; `dashboard_chat.py` streams tool-free Ollama
text and reuses local model preferences. Offline plan previews use
`planner.plan`. `companion.py` and the Node DO.IT client use the same API and
share sessions/tasks with the dashboard. The native OpenJarvis CLI/MCP path is
preserved. See [DASHBOARD_API.md](DASHBOARD_API.md) for contracts and
[UNIFIED_PLATFORM_AUDIT.md](UNIFIED_PLATFORM_AUDIT.md) for scope.
