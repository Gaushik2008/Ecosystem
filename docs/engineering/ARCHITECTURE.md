# Architecture overview

`cli.py` and `mcp_server.py` are entry points. `router.py` combines offline analysis, optional guarded classifier calls, platform profiles, readiness probes, and local aggregate feedback. `delegate.py` creates read-only decisions. `dispatch.py` builds argv-based plans and owns bounded subprocess execution. `stack.py` starts and stops configured local services using atomic state and process identity checks. `storage.py` provides local JSON replacement and writer locks. The Freebuff adapter is optional Node code with a locked SDK dependency.

The new `tasks.py` ledger wraps only the synchronous CLI `run` flow. The CLI creates an awaiting-approval record, requires the existing confirmation, transitions through approved/running, then stores a terminal state and exit status. On inspection after restart, approved or running records become interrupted. Nothing is resumed automatically. MCP execution continues to use its existing confirmation plus environment opt-in.

The ledger records platform, timestamps, state, exit code, UUID and a process-keyed HMAC approval binding. It does not retain task text, paths, argv, output, or secrets.
