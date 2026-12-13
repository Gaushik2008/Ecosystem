# Security review

- CLI execution continues to require interactive confirmation unless `--yes` is provided.
- MCP launches still require both `confirm: true` and `JARVIS_HUB_ALLOW_RUN=1`.
- The task keyed approval digest binds the ledger transition to platform, argv, working directory and task input. It does not authorize future work.
- Persisted records are allow-listed, versioned, capped at 200, and written through the existing atomic JSON writer under an OS lock. The ledger refuses malformed or unknown versions without overwriting them.
- Task text, directory, command arguments, process environment and output are not stored. Output remains visible in the invoking terminal as before.
- Run history inspection uses a per-task OS lock to distinguish a live runner from a process that exited. Unlocked approved/running entries become interrupted and are never replayed.
- `tasks show` exposes only the safe record fields. No raw prompt MCP status tool was added.

Remaining review: exercise Windows `msvcrt` locking and Windows process interruption on a native runner. The new ledger is foreground-only and does not persist PIDs, so it cannot cancel work after its owning process exits.

Workflow execution requires both the environment opt-in and an affirmative
answer for each step. Input comes only from the original CLI arguments.
Runner responses are JSON-quoted on stderr and never parsed as actions.
A later agent can still read files written by an earlier one. Review the
working directory before approving further work. The status code in history
is the hub outcome (0 or 1), not the underlying provider process code.

The background worker now observes launcher exit without reaping the leader.
It terminates the process group before collecting the leader, preventing a
same-group descendant from outliving a completed task or reusing the leader PID.
