# Engineering plan

- [x] Inspect current main, interfaces, safeguards, and run the baseline suite.
- [x] Add bounded task lifecycle records to the existing foreground CLI run path.
- [x] Add restart recovery that marks approved/running work interrupted without re-executing it.
- [x] Add deterministic task transition, corruption, privacy, and interruption tests.
- [x] Review cancellation ownership, lifecycle edge cases, package smoke tests, and compatibility.
- [x] Add concise architecture/security/operations notes and final test report.
- [x] Push feature branch and open a PR targeting main.
- [x] Observe green remote CI for the test stabilization checkpoint (`f21ead1`).
- [ ] Observe green remote CI for the latest task-lock recovery commit.

The ledger is intentionally not a background worker. A future supervisor requires separate process ownership and cancellation design before claiming persistent execution.
