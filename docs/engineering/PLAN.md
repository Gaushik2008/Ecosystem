# Engineering plan

- [x] Inspect current main, interfaces, safeguards, and run the baseline suite.
- [x] Add bounded task lifecycle records to the existing foreground CLI run path.
- [x] Add restart recovery that marks approved/running work interrupted without re-executing it.
- [x] Add deterministic task transition, corruption, privacy, and interruption tests.
- [x] Review cancellation ownership, lifecycle edge cases, package smoke tests, and compatibility.
- [x] Add concise architecture/security/operations notes and final test report.
- [x] Push feature branch and open a PR targeting main.
- [x] Observe green remote CI for the task-lock recovery checkpoint (`b58e81b`).
- [x] Verify the documentation checkpoint (`2e00c66`) on all four CI jobs.

The foreground ledger remains separate from the POSIX background supervisor. The supervisor uses live child handles and POSIX process groups rather than persisted PIDs. Default queued payloads remain ephemeral; explicit `--persist-payload` permits restart recovery only for work still known to be queued. Started work is never replayed.

- [x] Validate approval parameters again before dispatch and bound ledger reads.
- [x] Verify sequential CLI execution and failure stops with offline executables.
- [x] Exercise eight concurrent writers and recover abandoned creation.
- [x] Report service diagnostics and test the wheel with OpenJarvis and FCC.
- [ ] Validate native process and lock behavior on Windows and macOS.
- [ ] Verify Freebuff host MCP configuration and account-backed results.

Phase III follow-up added opt-in durable queue payloads with permissions, bounds,
and fail-closed recovery. See `WORKLOG.md` and `TEST_REPORT.md` for evidence.

- [x] Expose authenticated workflow checkpoint list/status over read-only MCP tools.
- [x] Expose safe foreground/background task list over read-only MCP.
- [x] Add bounded background task priority with FIFO tie-breaking and v1 history/payload migration.
- [x] Verify full suite, packaging, and remote CI for queue priority.
- [x] Give the durable payload format its own v2 envelope and reject mixed-version shapes.
- [x] Verify full suite, packaging, and remote CI for durable payload envelope v2.
- [x] Propagate CLI workflow cancellation to the currently running foreground task.
- [x] Verify cross-terminal workflow cancellation against a disposable subprocess.
- [x] Verify full suite, package installation and CI for workflow cancellation.
- [x] Add read-only workflow state watching.
- [x] Verify full suite, package installation and CI for workflow watching.
- [x] Execute user-supplied workflow dependency graphs in stable topological order.
- [x] Verify broad tests, package installation and remote CI for DAG execution.
