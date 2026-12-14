# Security review

- CLI execution continues to require interactive confirmation unless `--yes` is provided.
- MCP launches still require both `confirm: true` and `JARVIS_HUB_ALLOW_RUN=1`.
- The task keyed approval digest binds the ledger transition to platform, argv, working directory and task input. It does not authorize future work.
- Persisted records are allow-listed, versioned, capped at 200, and written through the existing atomic JSON writer under an OS lock. The ledger refuses malformed or unknown versions without overwriting them.
- Foreground task text, directory, command arguments, process environment and output are not stored. Output remains visible in the invoking terminal as before. Background task text and directory remain in memory by default; explicit `--persist-payload` is the documented exception.
- Run history inspection uses a per-task OS lock to distinguish a live runner from a process that exited. Unlocked approved/running entries become interrupted and are never replayed.
- `tasks show` exposes only the safe record fields. No raw prompt MCP status tool was added.

Remaining review: exercise Windows `msvcrt` locking and Windows process interruption on a native runner. The foreground ledger does not persist PIDs. The background supervisor is POSIX-only, tracks live process handles in its single-writer daemon, and does not signal a stored PID after restart.

Workflow execution requires both the environment opt-in and an affirmative
answer for each step. Input comes only from the original CLI arguments.
Runner responses are JSON-quoted on stderr and never parsed as actions.
A later agent can still read files written by an earlier one. Review the
working directory before approving further work. The status code in history
is the hub outcome (0 or 1), not the underlying provider process code.

The background worker now observes launcher exit without reaping the leader.
It terminates the process group before collecting the leader, preventing a
same-group descendant from outliving a completed task or reusing the leader PID.

## Durable background payload opt-in

Background payload persistence requires `--persist-payload` in addition to
`--approve` and `JARVIS_HUB_ALLOW_RUN=1`. It is limited to non-sensitive
OpenJarvis requests accepted by the existing validator. The payload file is
separate from safe history, atomically replaced under the private supervisor
directory, required to be a private regular file owned by the current user,
capped at 32 records/256 KiB, and removed after terminal state. The
daemon reloads only payloads associated with rows still marked queued. Running
and uncertain work is never replayed. A malformed file is preserved and
causes startup to fail closed. Stored prompts remain readable to the same
operating-system account; this is access restriction, not encryption. Avoid
opting in for secrets or data you do not want persisted locally.

The new MCP workflow inspection tools only return authenticated checkpoint
metadata. They omit bindings and task input, never launch or cancel work, and
do not persist their stale-owner observation. Tool schemas reject extra
arguments.

## Independent review sandbox (development foundation)

`review.py` resolves authenticated workflow artifacts, verifies them again when
staging, seals the bounded inputs in memory-backed files and mounts those files
read-only by descriptor. It executes only inside Linux
user/PID/network/IPC/UTS namespaces when Bubblewrap and `prlimit` pass an actual
runtime probe. Host home, Git metadata, source
workspace, environment credentials and host loopback are not mounted or
available to the sandboxed process. Output, wall time, tmpfs, and per-process
resource use are bounded. Regression tests exercise these boundaries on the
development host.

No provider is registered as a secure reviewer, and no workflow completion
state depends on an AI verdict. Provider CLIs are not run unrestricted as a
fallback. The sandbox does not restrict which binaries the reviewer can execute
inside its namespace, has no aggregate cgroup resource budget, and relies on
the host kernel and Bubblewrap. Windows/macOS and Linux hosts without working
user/network namespaces are unsupported and fail closed. Verdict evidence is
limited to exact quotes from verified artifacts; this checks provenance, not
reasoning truth. Full threat model and test claims are in
[REVIEW_SANDBOX.md](REVIEW_SANDBOX.md).

MCP `task_list` returns foreground/background task metadata only. It omits the
approval digest and raw prompt, rejects nonempty arguments, and does not write
stale-run recovery status. Ownership can be reported as `ownership_unverified`
when a lock file cannot be trusted; the read tool never signals a PID.

Queue priority is bounded to integer values 0–9 and defaults to 0. It affects
scheduling only; approval still verifies the execution parameters. Persisted
records validate exact types and bounds. Legacy records receive the default
priority 0. Durable payload envelope version 1 accepts only the historical
request shape; version 2 requires priority. Priority cannot change process
permissions or bypass approval.

Cross-terminal workflow cancellation is bound to the active task ID already
stored in the authenticated workflow checkpoint. The workflow ledger lock is
released before requesting the task cancellation marker, avoiding lock-order
inversion. The task owner performs process-group cleanup; cancellation does not
signal an arbitrary or persisted PID.

`workflows watch` uses the authenticated, binding-redacted public snapshot and
does not write recovery state. Its output contains workflow metadata and task
IDs, not prompts, approval bindings or provider output.

User-supplied workflow dependencies are bounded to five steps, validate all
1-based references, reject self-edges, duplicate edges and cycles before
checkpoint creation, and are compared against authenticated checkpoint edges
before resumption. Steps execute serially; dependency declarations do not grant
parallel workspace access or skip individual launch approvals.

`goal execute` accepts only generated software/research steps with action
`propose`. Sensitive local-only and manual desktop handoff plans stay preview
only. The goal is carried in memory as part of each step and remains subject to
the ordinary per-step approval; workflow checkpoints retain no raw goal text or
provider response. Execution still requires `JARVIS_HUB_ALLOW_RUN=1`.

Supervisor task history is now checked with `lstat` and rejected unless the
file is regular, owned by the current POSIX user, and has no group/other
permissions. Its containing directory receives the same ownership and privacy
check. This prevents symlink traversal and accidental exposure of local queue
metadata; legacy JSON schema migration remains supported for private files.

## Serial workflow authorization

The operator explicitly supplies the reviewed fingerprint and execution gate.
The policy rejects sensitive keyword matches, changes in executable content or
directory identity, unapproved categories, fallback and retries. It rechecks
the policy file before each launch. The executable and working directory are
resolved to absolute paths. This assumes a trusted host, policy and provider.
Concurrent hostile filesystem replacement, provider configuration changes and
unrecognized sensitive data remain risks. No network or filesystem sandbox is
provided. See [policy limits](POLICY.md).
