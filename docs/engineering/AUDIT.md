# Engineering audit

## Repository state

The inspected base was `origin/main` at `eebb9c9`, with a clean worktree. The project is a Python 3.10+ stdlib-first CLI and stdio MCP server. Core modules cover keyword and optional HTTP classification, profile scoring, explicit task launch, a bounded subprocess adapter, local JSON configuration and feedback, and stack process tracking. An optional Node bridge runs the pinned Codebuff SDK. DO.IT has a manual handoff. No CI workflow, issue tracker metadata, or engineering docs directory was present in this checkout.

## Baseline

Python 3.10.12, Node 22.13.1. `python3 -m pytest -q --tb=short` passed 130 tests before changes. Loopback fixtures require socket permission. Existing integration scripts use isolated temporary homes and fixtures.

## Findings by impact

1. **High — runs were not inspectable after invocation.** CLI `run` asked first and honored the safety gates but had no durable state. A crash left users unable to distinguish completion from interruption. Addressed in this branch with a privacy-preserving foreground run ledger.
2. **Medium — no CI workflow.** Unit and offline integration checks were documented and locally runnable but not automated.
3. **Medium — cross-platform lifecycle evidence is incomplete.** Linux paths are exercised. Windows/macOS lock and process ownership paths remain unverified.
4. **Medium — real account integrations remain unavailable.** OpenJarvis and FCC have deterministic local checks. Freebuff SDK behavior has offline adapter tests. Freebuff MCP host schema and live account execution, DO.IT GUI actions, and model quality remain unverified.

## Constraints

Keep explicit confirmation and `JARVIS_HUB_ALLOW_RUN=1` for MCP execution. No raw task prompt, path, or output is stored by the new ledger. No provider inference or paid account is used in tests. Main is the PR base and remains unchanged in this mission.
