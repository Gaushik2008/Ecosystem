# NOCA audit and lightweight integration (2026-12-25)

[NVIDIA NOCA](https://github.com/NVIDIA/NOCA) is a research toolkit for computer-use
agents. Its agent (Python, Pydantic AI) runs inside an NVIDIA OpenShell sandbox and
drives a separate target VM through three HTTPS services. A Go CLI creates the VMs and
sandboxes. Licence: Apache-2.0.

Ecosystem took **ideas only**. No NOCA code, image, service or dependency was copied or
installed, so no Apache-2.0 notice is required; the source of each idea is credited in
the module docstring and here.

## Audit

| Capability | Status in Ecosystem | Where | Action |
| --- | --- | --- | --- |
| Planner–Executor–Assessor | Was partial: planner and executors existed, no independent assessor | `planner.py`, `hq_workflows.py`, new `assessor.py` | **Added the assessor** |
| Independent task assessment | Was missing for Command Centre workflows | `assessor.py` | **Added** |
| Deterministic result verification | Already implemented | `verification.py` (artifact checks), step check in `hq_workflows.py` | Reused |
| Structured execution traces | Already implemented; no per-workflow reader | `db.record_event`, hash-chained `computer_use/audit.py` | **Added** `GET /v1/hq/workflows/{id}/trace` |
| Task artifact collection | Already implemented | `artifacts.py`, `/v1/workflows/{id}/artifacts` | Reused |
| Credential isolation | Already implemented | provider environment filtering (`tests/test_provider_isolation.py`), secret redaction | Reused |
| Filesystem access restrictions | Already implemented | `computer_use/paths.py`, `computer_use/filesystem.py` | Reused |
| Network access restrictions | Already implemented | browser tools bound to the approved origin; review sandbox runs with `--unshare-net` | Reused |
| Lightweight MCP tool integration | Partial: Ecosystem is an MCP **server** (stdio, standard library) | `mcp_server.py` | Reused; MCP **client** not added (see below) |
| Isolated browser automation | Already implemented without Playwright | `computer_use/browser.py`: Chrome DevTools Protocol, dedicated private profile, one browser, per-call approval | Reused |
| Computer-use evaluation benchmarks | Partial: 150 deterministic security scenarios | `evaluation.py` | Reused; OSWorld-style benchmarks rejected |
| On-demand, read-only desktop observation | Already implemented | `desktop.screenshot`: one capture per approved call, to an approved file; nothing runs continuously | Reused |
| Resource-aware agent scheduling | Was partial: bounded workers, no resource check | `hq_workflows.py`, `jarvis_health.pressure` | **Added** |

## What was added

1. **Independent assessor (`assessor.py`).** When every step reports success, the
   assessor re-reads each step's task record from the ledger and gives each completion
   criterion a verdict: *satisfied*, *unmet* or *unknown*, with the evidence it used
   (task id, final state, exit code, output hash). The workflow succeeds only if every
   verdict is *satisfied*. A step whose evidence is missing or contradicts the executor
   is marked failed with the reason, and can be retried. No model is called.
2. **Resource-aware scheduling.** A step starts only when at least 1 GB of memory is
   available and the one-minute load is at most twice the CPU count. Otherwise it stays
   pending with a visible reason and is rechecked every second. Metrics that cannot be
   read (non-Linux) never block.
3. **Laptop limits.** One agent step runs at a time (`MAX_PARALLEL = 1`, was 2), in one
   workflow at a time; a second approved workflow queues. Local chat already allowed one
   model request at a time, and the browser manager already owns a single Chrome.
4. **Trace endpoint.** `GET /v1/hq/workflows/{id}/trace` returns the workflow's ordered
   events and its assessment.

## Rejected

| NOCA part | Reason |
| --- | --- |
| Full runtime, Go CLI, agent container image | Needs OpenShell and a target VM; prohibited and far over the memory budget |
| Target VMs (Multipass / SSH) and VM services | Additional virtual machines are prohibited |
| OpenShell sandbox | Needs privileged setup. The existing unprivileged Bubblewrap review sandbox stays |
| Pydantic AI agent framework | A second agent framework; Ecosystem has no runtime dependencies |
| Vision-driven desktop control (mouse/keyboard from screenshots) | Needs a large vision model and repeated screenshots |
| OSWorld, WebArena and similar benchmarks | Need VMs and paid model calls |
| Playwright as the automation engine | Unnecessary: the CDP browser tools already give an isolated profile with no extra dependency. Playwright remains test-only |
| MCP client, OAuth relay and broker | No MCP server is configured for Ecosystem to consume, and each one would be a new unsandboxed child process. Revisit when a concrete server is needed |
| Model-based assessor | Would add a second model call per workflow; the deterministic assessor covers the completion rule |
| Skills catalogue, context compaction | Already covered by Agency Agents roles and bounded context transfer in `multi_agent.py` |

## Limits now enforced

| Limit | Enforced by |
| --- | --- |
| One AI inference at a time | Workflow runner (one step, and none while a chat reply is active), chat sessions ("A model request is already active") |
| One active agent workflow | Workflow runner queue |
| One automated browser | Single `BrowserManager` |
| No extra VM, no GPU requirement, no new background service, no new dependency | Nothing of the kind was added |

A workflow step also waits while a chat reply is being generated. The reverse is not
enforced: chat stays available while an agent step runs, because a step can take up to
ten minutes and usually runs in a separate agent program.

## Resource use, before and after

`python scripts/perf_measure.py --idle-seconds 30` on the owner's laptop (8 threads,
15 GB RAM, no GPU). The machine was under heavy unrelated load (load average 7–15), so
the timing rows are noisy; idle CPU and memory are the comparable figures.

| Measure | Before | After |
| --- | --- | --- |
| Dashboard idle RAM (RSS) | 32.9 MB | 33.1 MB |
| Dashboard idle CPU, 30 s | 0.03 % | 0.0 % |
| Dashboard start to first response | 288 ms | 337 ms |
| CLI start | 279 ms | 378 ms |
| `GET /v1/hq` median | 3.0 ms | 4.9 ms |

Added memory is about 0.2 MB against a 1 GB target. No process, service, dependency or
model was added. The resource check reads `/proc/meminfo` and the load average only
when a step is ready to start.

## Verification (2026-12-25)

| Check | Result |
| --- | --- |
| Full suite before the change | 844 passed, 31 skipped |
| Full suite after the change | 848 passed, 31 skipped |
| Browser tests in real Chromium (`ECOSYSTEM_BROWSER_TEST=1`) | 24 passed, 1 skipped (needs the microphone speech fixture) |
| Intermittent failure seen once earlier | Not reproduced: 5 full runs, 4 of them two at a time at load average about 15, all passed. The failing test was never captured, so the cause is still unknown |
| CI on the first push (`430dd1a`) | Failed in 1 of 8 jobs (Python 3.11): `test_http_api_requires_auth_and_validates` saw a workflow from the previous test. Cause: the workflow scheduler thread was not joined on shutdown, so a pass still in flight saved into the next test's database. Fixed with `Runner.stop()`, called on dashboard shutdown. This race existed before and is a plausible, unproven cause of the earlier intermittent failure |
| Workflow failure recovery, crash recovery, changed-scope refusal | Pass (`tests/test_hq_workflows.py`) |
| Browser automation security (approved origin, private profile, approvals) | Pass (`tests/test_local_api.py`, `tests/test_dashboard_browser.py`) |
| Memory privacy | Pass (`tests/test_memory*.py`; DO.IT 483 Node tests) |
| DO.IT on the real desktop session | Pass: launch, EMO states through a task, window move through the window API, size control, privacy panel, dashboard stop then restart and reconnect, clean close |

Not checked, and why:

- Physical microphone, real spoken wake word, spoken mute and speech interruption: need
  a person at the laptop. Interruption and wake logic pass their unit tests only.
- Mouse drag and resize of the transparent overlay, and screenshots of it: this Wayland
  compositor does not allow automating or capturing them.
- Live Nebius inference: optional, no key configured, no paid credits used.
- Docker-based checks: no socket permission; group membership was not changed.
