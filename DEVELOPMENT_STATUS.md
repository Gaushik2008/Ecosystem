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
