# Explicit approval for a serial CLI workflow

Interactive approval remains the default. Version 1 supports public OpenJarvis
tasks in an exact directory, with one worker and no retries or fallback. Use
only with trusted executables, configuration, state, and workspace contents.
The controller checks the launch directory. It cannot confine subprocess file
access, enforce network isolation or detect every secret. Use an external
sandbox when those guarantees are required. Policies requesting network denial
are rejected. A local OpenJarvis installation may still call hosted models.

Copy config/workflow-policy.json.example outside the project, set the canonical
absolute directory and restrict the categories. Keep the file under trusted
operator control. From that directory, preview the exact steps offline.

```sh
jarvis-hub workflow --json --policy "$HOME/workflow.json" "compare tools" "implement code"
```

Review every provider, step, dependency, working directory and limit. To
authorize one invocation, supply the reviewed approval_scope value explicitly.

```sh
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub workflow --execute --policy "$HOME/workflow.json" \
  --approve-scope REVIEWED_FINGERPRINT "compare tools" "implement code"
```

The fingerprint is public and reproducible. It detects changes, provides no
authentication and can be reused by an operator. Never source it from a
provider response. A fresh invocation can repeat side effects. Resume retains
its existing interactive and retry review gates. MCP, background submission,
goal execution and direct run commands do not consume this policy.

The budget must cover 120 seconds per step, up to five steps. A monotonic
deadline limits runner time. Cleanup and database operations can take longer.
The controller checks the complete graph, policy file, executable identity and
contents, directory identity and selected environment paths before each launch.
Edits to provider configuration, dependencies or files inside the directory
may still change behavior. Revocation prevents subsequent launches and does
not stop an already running process. Use workflows cancel to request a stop.

## Version 2 on POSIX

Use config/parallel-policy.json.example for independent work in prepared,
trusted directories. Supply one canonical workspace and priority (0–9) per
step in input order. All workspaces must appear in directories. These paths
replace the global working directory for provider launches. They are part
of the reviewed fingerprint. No worktrees are created or merged automatically.
Use separate projects or isolated copies when file changes could overlap.

```sh
jarvis-hub workflow --policy "$HOME/parallel.json" --json --depends-on 3=1,2 \
  "implement parser tests" "implement API tests" "review code"
```

Review the JSON including each launch directory. Repeat with the execution
gate, --execute and --approve-scope as in version 1. Without dependency
declarations steps remain sequential. The scheduler orders ready steps by
descending priority then step number. The lower of max_workers and
provider_limit bounds concurrent launches (both 1–4). Overlapping working
directories serialize. [POSIX workspace locks](WORKSPACE_LOCKS.md) coordinate
cooperating processes. The preview reports topological_order. Execution reports
submission_order, including submitted work cancelled before launch.

A failure stops new submissions once observed. Running siblings drain before
the final state is published. Remaining unstarted steps become blocked.
Cancel via workflows cancel or Ctrl+C. If interrupted, inspect task history,
live processes and workspace effects before starting a fresh reviewed workflow.
There is no automatic replay or serial resume of version 2 runs. A dead parent
may leave a provider running after its locks release. Workflow status reflects
process outcomes and nonempty responses, without independent validation of
the resulting files. Dependencies impose ordering only. They do not transfer
provider responses or changes across directories.

### Version 2 contention retries

Set max_retries from 0 to 3 per step. Zero disables retries. The only retry
case is a POSIX workspace lock conflict before any provider process was
created. The controller uses randomized exponential delays starting at
100–200 ms and keeps the original step deadline. It checks the policy and
cancellation again before dispatch. No provider exit, timeout, stderr message
or uncertain result triggers replay or fallback. A fresh operator invocation
can still duplicate work. Inspect prior effects first.

### Version 3 provider failover

Version 3 keeps the version 2 workspace and concurrency rules. Its `providers`
allowlist must include the primary and every fallback. `fallback_providers`
names the explicit alternatives; `fallback` must be true exactly when that
list is non-empty. A positive `max_retries` bounds fallback attempts.
`config/failover-policy.json.example` shows the shape.

The controller binds provider plans and executable identities into the reviewed
scope. A fallback is attempted only when the runner classifies the primary as
unavailable before process creation and the alternative is available and
supports the task categories. It records provider_failover events and the final
task provider. A process launch, timeout, rate limit, exit failure or unknown
result is never replayed. Policies still require public tasks and allow network
access; network isolation is unavailable. Review provider data handling before
allowing external alternatives.
