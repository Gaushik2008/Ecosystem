# Ecosystem Architecture

Date: 2026-12-24
Package: `jarvis_hub` 0.3.0 (Python 3.10+)
Companion app: DO.IT (`DesktopAssistant`, Electron, shares the dashboard API)

## 1. Purpose

Ecosystem is a local-first orchestration layer for AI coding and personal
tasks. Local inference (Ollama on loopback) is the default. Hosted inference
uses Nebius Token Factory directly, is off by default, and requires explicit
per-request consent. Every action that can change files or run commands goes
through an approval bound to the exact operation.

## 2. Entry points

| Entry point | File | Role |
| --- | --- | --- |
| CLI | `src/jarvis_hub/cli.py` | `jarvis-hub` commands: profile, local, nebius, tasks, workflows, dashboard, evaluate, doctor, costs |
| MCP server | `src/jarvis_hub/mcp_server.py` | Read-only inspection tools over the authenticated ledger and workflows |
| Dashboard | `src/jarvis_hub/dashboard.py` | Loopback-only HTTP UI and v1 JSON/SSE API |
| DO.IT bridge | `src/jarvis_hub/companion.py` | Node DO.IT client shares dashboard sessions and tasks through the same API |
| Module | `python3 -m jarvis_hub` | `__main__.py` forwards to the CLI |

## 3. Module map

### Routing and planning
- `router.py` — deterministic offline task analysis, platform scoring, readiness probes, TTL probe cache, local feedback aggregate. Optional guarded classifier is only used when explicitly enabled.
- `delegate.py` — review-only decisions. Never executes.
- `planner.py` — deterministic offline plan previews.
- `preferences.py`, `profiles.py` — local model and platform preferences.

### Execution
- `tasks.py` / `db.py` — SQLite task ledger (schema version 3, `SCHEMA_VERSION` in `db.py`). Per-task OS locks, approval digest bound to platform/argv/cwd/task, event log, bounded history.
- `migrations.py` — one-time import of legacy JSON task, supervisor and workflow state into SQLite, validated and bounded.
- `dispatch.py` — argv-based launch plans and bounded subprocess execution. No shell strings.
- `providers.py` — provider adapters (OpenJarvis, FCC, Freebuff, DO.IT, review, Ollama, Codex, Antigravity, Nebius chat, NVIDIA NIM). Each adapter owns launch planning and availability; no automatic fallback to another provider.
- `workflow.py`, `scheduler.py` — typed step graphs, dependency validation, serial and approved parallel policies, checkpoints, watch stream.
- `supervisor.py`, `worker.py` — POSIX background queue with priorities 0–9, optional durable payloads, recovery rules (only provably never-started queued work may reload).
- `artifacts.py` — expiring dependency-scoped artifacts with SHA-256 + HMAC provenance, 64 KiB limit, untrusted context block.
- `policy.py` — optional workflow policy over complete step graphs. Provider output never supplies permissions.
- `multi_agent.py` — role assignment, bounded handoffs, collaboration plans, DAG execution.
- `review.py` — independent review foundations: artifact re-authentication, staged copies, sandboxed fixture review (`inconclusive` only; no compatible live reviewer adapter).
- `agency.py`, `agency_agents/` — higher-level agency flows.
- `research.py` — research intent detection and query plans.
- `checkpoints.py` — authenticated workflow checkpoint ledger.
- `workspace.py` — workspace acquisition and locks.
- `verification.py`, `acceptance.py`, `doctor.py` — checks and diagnostics.
- `metrics.py` — task/provider/timing aggregates from ledger events. No raw prompts.

### Computer use
- `computer_use/service.py`, `engine.py` — tool registry and engine with a state per tool.
- `computer_use/permissions.py` — single-use approvals bound to canonical scope digest, TTL, bounded store.
- `computer_use/paths.py` — canonical path checks, protected roots, symlink-safe reads (directory file descriptors).
- `computer_use/filesystem.py`, `terminal.py`, `system.py`, `browser.py`, `desktop.py`, `ws.py` — bounded file operations, managed processes, system info, Chrome DevTools browser control, desktop capabilities (AT-SPI/X11), WebSocket client.
- `computer_use/audit.py` — hash-chained audit log of tool operations.
- `computer_use/intents.py`, `contracts.py` — intent parsing, operation schema validation, canonical JSON.

### Inference
- `local_ai.py` — hardware detection, Ollama status, model recommendation, warm-up/unload, context size.
- `dashboard_chat.py` — tool-free local chat streaming through Ollama; reuses local model preference.
- `nebius.py` — direct Nebius Token Factory adapter. Configuration is fail-closed; budget reservations are atomic; requests are one bounded call with no retry or redirect; optional SSE streaming, tools/JSON format validation (data only, never executed), model discovery.
- `nim.py` — NVIDIA NIM adapter, explicit opt-in, fixture-verified.
- `local_api.py` — process-local service adapters for the dashboard: approvals, bounded results, tasks, workflows, artifacts, preferences, providers, diagnostics.
- `dashboard_sessions.py` — bounded in-memory conversation sessions.
- `usage.py` — separate usage/cost ledger (`model-usage.json`); costs are estimates from configured prices, never billed amounts.
- `storage.py` — atomic JSON writes and writer locks.
- `http_client.py` — bounded HTTP helper (no automatic redirects or retries in cloud paths).
- `operating_profile.py` — `hackathon` / `local` / `hybrid`.

### Evaluation and external integration
- `evaluation.py`, `memory_evaluation.py` — deterministic offline behavioral checks (2,080 total).
- `ecosystem.py`, `openjarvis_integration.py`, `openjarvis_launcher.py`, `stack.py`, `feedback.py`, `classifier.py` — integration and local service lifecycle.

## 4. Data stores

All local state lives under `JARVIS_HUB_HOME` (or the default user state
directory), in private directories checked for ownership and permissions.

| Store | Format | Contents |
| --- | --- | --- |
| `ecosystem.db` | SQLite, schema 3, WAL | Tasks, events, workflow checkpoints/dependencies, artifacts, migration markers |
| `memory.db` | SQLite, separate file | Personal memory entries (`memory_entries`) |
| `model-usage.json` | JSON, atomic | Token/request counts and estimated cost, per provider |
| Nebius budget file | JSON, atomic, fail-closed on corruption | Daily/monthly request counters |
| Audit log | JSON Lines, hash-chained | Computer-use tool events |
| Workflow/task payloads | private directories, 0600 | Optional durable queue payloads |

Task history does not store task text, argv, outputs or secrets. Memory is
never included in cloud requests.

## 5. Main flows

### Local chat with memory
1. Dashboard authenticates the per-process bearer token from the discovery
   file (loopback only).
2. `dashboard_chat` streams from Ollama loopback.
3. `memory.recall_for_chat` adds matching memory with a disclosure filter;
   prompts of recursive recall turns are excluded from later extraction.
4. Usage ledger records local tokens (no cloud request).

### Nebius request
1. `operating_profile` must allow Nebius (`local` refuses before any request).
2. `JARVIS_HUB_NEBIUS_ENABLED=1`, valid `NEBIUS_API_KEY`, valid model ID.
3. Per-request consent (`--approve` or dashboard checkbox).
4. Atomic budget reservation (daily 5, monthly 25 by default; configurable).
5. One bounded HTTPS POST to `https://api.tokenfactory.nebius.com/v1/chat/completions` (or `GET /v1/models` for discovery). No retries, no redirects, no cloud fallback.
6. Only the current prompt (and optional specialist guidance) is sent. No memory, history, files or tools.
7. Usage/estimated cost appended to `model-usage.json`; budget file updated.

### Approved task or workflow
1. Request creates an awaiting-approval record and a plan.
2. User gives explicit confirmation; approval digest binds platform, argv, cwd and task.
3. Foreground runner executes with a per-task OS lock; state transitions are committed in one SQLite transaction.
4. Terminal state, exit code and bounded events are stored. Nothing resumes automatically. Running work after a crash is marked interrupted.

## 6. Deployment model

- Single user, single machine. No server deployment, no hosted backend, no
  database service. No paid resources were created.
- Dashboard binds `127.0.0.1` only. The discovery file holds origin, port and token and is written with private permissions.
- DO.IT is a separate Electron app (Linux, Windows, Android target). It
  connects to the dashboard over loopback and stores private data under its
  own user-data directory.

## 7. Related documents

- [MEMORY_ARCHITECTURE.md](MEMORY_ARCHITECTURE.md)
- [SECURITY_MODEL.md](SECURITY_MODEL.md)
- [PRIVACY.md](PRIVACY.md)
- [engineering/ARCHITECTURE.md](engineering/ARCHITECTURE.md) — detailed execution, ledger, workflow, supervisor and agent-boundary statements
- [engineering/DASHBOARD_API.md](engineering/DASHBOARD_API.md) — API contract
- [engineering/PROVIDERS.md](engineering/PROVIDERS.md), [engineering/POLICY.md](engineering/POLICY.md)
- [engineering/NEBIUS_TOKEN_FACTORY.md](engineering/NEBIUS_TOKEN_FACTORY.md)
- [engineering/ARTIFACTS.md](engineering/ARTIFACTS.md), [engineering/REVIEW_SANDBOX.md](engineering/REVIEW_SANDBOX.md)
- [engineering/BENCHMARKS.md](engineering/BENCHMARKS.md)
