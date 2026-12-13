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

The ledger is intentionally not a background worker. A future supervisor requires separate process ownership and cancellation design before claiming persistent execution.

- [x] Validate approval parameters again before dispatch and bound ledger reads.
- [x] Verify sequential CLI execution and failure stops with offline executables.
- [x] Exercise eight concurrent writers and recover abandoned creation.
- [x] Report service diagnostics and test the wheel with OpenJarvis and FCC.
- [ ] Validate native process and lock behavior on Windows and macOS.
- [ ] Verify Freebuff host MCP configuration and account-backed results.
