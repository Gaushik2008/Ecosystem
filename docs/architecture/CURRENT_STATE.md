# Ecosystem current state

> **Historical snapshot.** This audit records `main` at `41bd756` (PR #37). It is
> superseded for the current `main` by [the 20 December audit](../engineering/AUDIT_2026-12-20.md).
> Later merged PRs #39 and #42–#47 add the dashboard and companion API, computer-use
> broker, persistent memory, Agency Agents specialists, conversation execution
> controls and scoped background acceptance.

Audit date: 19 December 2026. Source of truth:
`https://github.com/Gaushik2008/Ecosystem`, audited at `main`
`41bd756a030caf1ca436995d760545f1c38542fe` (merge of PR #37).

This document records what is present on `main`, what was actually verified in
this audit, and what remains guarded, experimental, unmerged or absent. The
target design is in [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md). Gaps and
branch recommendations are in [GAP_ANALYSIS.md](GAP_ANALYSIS.md) and
[IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md).

## 1. Verification results

All commands below ran in an isolated clone of `origin/main`. No laptop state,
credentials or external model account was used.

| Check | Command | Result | Notes |
| --- | --- | --- | --- |
| Python test suite | `python3 -m pytest -q tests` | **512 passed** in 53.70 s | Python 3.10.12; no failures or skips |
| Node adapter suite | Node 22.23.5 `node --test tests/freebuff.test.mjs` | **6 passed**, 0 failed | Host default `node` is v12.22.9 and lacks `--test`; Node 22 is under `~/.nvm` |
| Source compilation | `python3 -m compileall -q src` | Passed | |
| Wheel build | `python3 -m pip wheel . --no-deps --wheel-dir dist` | Passed | `jarvis_hub-0.3.0-py3-none-any.whl` (149,462 bytes). `python3 -m build` is not installed on this host, so the documented `pip wheel` path was used |
| Isolated install smoke | `python3 scripts/check_install.py dist/jarvis_hub-0.3.0-py3-none-any.whl` | Passed | Output: `Wheel 0.3.0 passed installation, dependency, asset, CLI, storage and MCP checks.` |
| Stale diff check | `git diff --check` | Passed | |
| Live wrapper commands | Isolated `JARVIS_HUB_HOME`, `PYTHONPATH=src python3 -m jarvis_hub doctor --json` and `overview` | Ran | See provider snapshot below; no inference was started |

### Host provider snapshot (read-only)

The audit host reports:

- `jarvis` (installed launcher wrapper), `fcc-claude`, `claude`, `freebuff`,
  `ollama`, `bwrap` and `prlimit` are on `PATH`.
- FCC proxy health at `http://127.0.0.1:8082/health` answered; `jarvis` health
  at `http://127.0.0.1:8000/health` was not answering at audit time.
- Default `node` is v12.22.9, so Node.js is reported as a warning; Node 22 is
  available separately for adapter tests.
- Overview (with isolated state) reported: workspace `/tmp/ecosystem-arch/repo`,
  Git branch `main`, provider `automatic`, `openjarvis=ready`,
  `claude_code_fcc=reachable (unverified)`, `freebuff=CLI only`,
  `desktop_assistant=manual handoff`, model `qwen3.5:4b (engine: ollama)`, and
  zero tasks, workflows, verification events and review evidence.
- No live inference was run in this audit. In particular, FCC proxy health does
  not prove model ids, Node plugin compatibility or authentication.

## 2. GitHub state fetched

### Pull requests

| PR | Head branch / commit | State | Mergeable state | Hosted checks | Assessment |
| --- | --- | --- | --- | --- | --- |
| #38 | `integration/omega-backend-20261219` / `937a46594084dbc3f994982bca26f242647c861a` | OPEN, draft | MERGEABLE, CLEAN | Green before billing block (runs `50439107164`, `50439116161`) | Valuable opt-in foreground Omega adapter; fixture-tested, not live-tested. Local focused run fails 7 Omega cases under host umask 002 (see below) |
| #39 | `codex/jarvis-dashboard-v1-20261219` / `591e26a10c63f514b845cdc335b6330112a859cc` | OPEN | MERGEABLE, CLEAN | Green (runs `50442908381`, `50442942271`), including `dashboard-browser` | Valuable authenticated local dashboard and companion API v1; browser and live Ollama inference not run in this audit |
| #40 | `docs/agentic-operating-layer` / `33a4a4e40000bf84c42e73cdb879d047c395f3bd` | OPEN | MERGEABLE, UNSTABLE | Failed: GitHub Actions billing/capacity annotation | Documentation-only README product vision; no code changes |

Merged/closed history: PR #34, #36 and #37 are merged; PR #35 is closed because
its head was already an ancestor of `main` through PR #36. PR #37 is the latest
main merge and includes the native overview/diagnostics improvements.

### Branches and tags

- **29 remote branches** exist besides `main` (plus the symbolic `origin/HEAD`).
- **26** of those branches have zero commits outside `main`; they are merged
  ancestors kept for history.
- **3** branches contain one unique commit each: the three open PR branches
  above. All three are based directly on `41bd756a030caf1ca436995d760545f1c38542fe`.
- **No release tags** exist locally or through the GitHub tags API.

### CI blocker

The post-merge `main` run `50416179477` succeeded. Earlier PR #38 and #39 runs
passed. PR #40 runs `50448455026` and `50448458966` failed before any step ran
with the GitHub annotation:

> The job was not started because recent account payments have failed or your
> spending limit needs to be increased. Please check the 'Billing & plans'
> section in your settings

This is an account/billing blocker, not a test failure. Hosted checks cannot be
trusted for new commits until it is resolved. No check was bypassed and no
merge was performed in this audit.

### Focused verification of unmerged branches

- **PR #39** in an isolated worktree: full suite **533 passed, 2 skipped** in
  67.59 s; focused `tests/test_dashboard.py` **21 passed, 1 skipped** (browser
  test skips because Chromium is unavailable on this host); Node tests
  `freebuff.test.mjs` + `doit.test.mjs` **9 passed**; compilation passed. Hosted
  CI ran the Chromium browser job successfully.
- **PR #38** in an isolated worktree: `tests/test_omega.py` plus
  `tests/test_providers.py` **38 passed** when run with `umask 022`. Under the
  audit host's default `umask 002`, **7 Omega cases fail** because the test
  fixture creates `agent.json` without restricting group write (mode `0664`),
  while the provider correctly rejects group/world-writable specs. This is a
  test-portability defect in the branch, not a provider security failure.

## 3. Architecture as built on main

Ecosystem is a Python 3.10+ standard-library CLI, stdio MCP server and native
OpenJarvis integration layer. Runtime dependencies are optional external tools
(OpenJarvis, FCC/Claude Code, Freebuff SDK, Ollama, DO.IT, Bubblewrap). The
native chat interface is OpenJarvis; Ecosystem does not provide another chat
terminal in `main`.

```mermaid
flowchart TD
  U[User] --> CLI[jarvis-hub CLI]
  U --> OJ[Native OpenJarvis chat / MCP]
  CLI --> ECO[ecosystem.py live commands and overview]
  OJ --> MCP[mcp_server.py stdio JSON-RPC]
  MCP --> ECO
  MCP --> DEL[delegate / router / planner]
  ECO --> DEL
  ECO --> PROBE[Provider probes / doctor / stack]
  DEL --> POL[policy.py workflow scope]
  DEL --> DISP[dispatch.py bounded runner]
  POL --> WF[workflow / checkpoints / scheduler]
  WF --> DISP
  DISP --> PROV[providers.py adapters]
  PROV --> EXT[OpenJarvis / FCC / Freebuff SDK / DO.IT handoff]
  DISP --> LOCK[POSIX workspace locks]
  DISP --> VERIFY[verification.py artifact checks]
  WF --> DB[(SQLite ecosystem.db)]
  WF --> ART[artifacts.py dependency transfer]
  ART --> REVIEW[review.py sandbox foundation]
  SUP[supervisor.py POSIX queue] --> WORKER[worker.py]
  WORKER --> PROV
  SUP --> DB
  STACK[stack.py FCC / Jarvis / DO.IT] --> EXT
  METRICS[metrics.py read-only aggregates] --> DB
```

### Module inventory

| Module | Responsibility | Verified state and constraints |
| --- | --- | --- |
| `cli.py` | Main CLI: recommend, delegate, plan, run, workflow, goal, workflows, tasks, supervisor, up/status/down, doctor, metrics, mcp, config, install helpers, overview, command | Tested by the 512-case suite; packaging smoke covers CLI entry points |
| `mcp_server.py` | Newline-delimited JSON-RPC 2.0 over stdio; 16 tools (`platform_*`, task/workflow status, `ecosystem_command`, services, doctor, metrics) | Tested; launch and service tools require `confirm=true` and `JARVIS_HUB_ALLOW_RUN=1`; read-only status tools reject unknown arguments |
| `profiles.py`, `router.py`, `classifier.py`, `feedback.py` | Capability scoring, keyword rules, optional guarded LLM classifier, aggregate local ratings, retained-outcome adjustment | Tested; weights are heuristics; keyword sensitivity can miss private data; optional LLM is loopback by default and hidden consent flags apply |
| `delegate.py`, `planner.py` | Read-only proposals and deterministic software/research goal templates; optional review-only assisted preview | Tested; private tasks become `local_only`; DO.IT is a manual handoff; preview is not execution authority |
| `providers.py`, `dispatch.py` | Reviewed adapter registry, launch plans, argv-only execution, minimal environment, bounded output, timeout, cancellation, error taxonomy, node runtime probe | Tested; OpenJarvis/FCC/Freebuff/DO.IT + guarded review provider. FCC flags unverified; Freebuff SDK flags unverified; no live inference in tests |
| `policy.py` | Strict reviewed workflow policies v1 serial, v2 POSIX parallel/DAG, v3 provider fallback; reproducible fingerprint; pre-launch checks | Tested; rejects sensitive tasks, network isolation requests, missing capabilities and changed scope; review not enabled |
| `workflow.py`, `checkpoints.py`, `scheduler.py` | Bounded serial/DAG foreground workflows, dependency validation, authenticated checkpoints, watch/cancel/resume, POSIX parallel coordinator, failsafe cancellation | Tested; resume rejects changed graph/inputs; no automatic replay; parallel POSIX only |
| `db.py`, `migrations.py`, `tasks.py` | SQLite schema v3 storage, legacy JSON migration, task ledger, attempts, approvals, ownership, workflows, artifacts, review evidence, events, metrics source | Tested; WAL, integrity checks, private file checks, bounded pruning, atomic state transitions |
| `supervisor.py`, `worker.py` | POSIX single-writer background queue, Unix-socket control, priorities 0-9, opt-in durable queue payloads, worker revalidation, process-group cleanup | Tested; background execution supports only OpenJarvis on POSIX; queued ephemeral work is blocked after restart; started work is never replayed |
| `workspace.py` | POSIX `flock` locks on ancestors (shared) and target directory (exclusive); lock FDs inherited by provider processes | Tested; cooperating processes only; Windows falls back without workspace locking |
| `artifacts.py`, `verification.py` | Dependency-scoped 64 KiB verified UTF-8 artifact transfer in private SQLite with HMAC/SHA-256; symlink-safe path verification with 8 MiB limit | Tested; POSIX verification; Windows artifact transfer unsupported; content is passed as untrusted data |
| `review.py` | Fail-closed Bubblewrap/prlimit/memfd review sandbox, request builder, verdict parser, deterministic fixture | Sandbox fixture tested on Linux; always inconclusive; no model provider enabled; workflow review is rejected |
| `metrics.py`, `doctor.py` | Read-only aggregate execution report; environment checks without secret printing | Tested; metrics derive from retained records and do not prove correctness or liveness |
| `stack.py`, `storage.py` | Local service startup/health/stop with PID ownership state, atomic JSON, exclusive writer locks, private state directory | Tested with stand-in services; Linux ownership uses boot ID/start ticks; Windows/macOS identity handling and live FCC/DO.IT startup remain unverified |
| `preferences.py` | Private provider/model/project/workspace preferences, validated model ids | Tested; model switching currently interacts with local Ollama only |
| `openjarvis_integration.py`, `openjarvis_launcher.py` | Supported-hook installer, backups, MCP server config merge, native prompt override, `jarvis` wrapper with live overview and deterministic slash commands | Offline install/launcher tests pass; live launcher behavior was reported earlier; wrapper patches an OpenJarvis internal input hook and is maintenance-sensitive |
| `runners/freebuff/` | Optional Node bridge to pinned `@codebuff/sdk` 0.10.7; 20-step bound; locked dependency tree | Six offline Node tests; no live account run; SDK and API key absent on audit host |
| `openjarvis_launcher.py` | Wrapper bridge for bare `jarvis` and `jarvis chat`; prints overview, intercepts slash commands via `jarvis-hub command`, then runs native OpenJarvis chat with a lean tool list | Offline tested; internal `chat_cmd._read_input` hook is not a stable public OpenJarvis API |

## 4. Capability status

| Capability | Status | Evidence and boundary |
| --- | --- | --- |
| Task analysis, scoring and recommendations | **Implemented and verified** | Keyword classifier, optional LLM fixture, profiles, feedback and retained-outcome tests |
| Read-only delegation and goal previews | **Implemented and verified** | CLI/MCP tests; preview cannot launch |
| Native OpenJarvis integration | **Implemented; live environment not re-run in this audit** | Supported hooks only; MCP server config, prompt override, wrapper, overview and slash commands tested offline; launcher depends on OpenJarvis internals |
| OpenJarvis foreground execution | **Implemented and fixture-tested** | `jarvis ask` argv plan; live inference not run in this audit |
| POSIX background supervisor | **Implemented and verified on POSIX** | Queue, priority, durable payload opt-in, recovery, cancellation and worker cleanup tests; OpenJarvis only |
| FCC foreground adapter | **Implemented; inference unverified** | Launcher and proxy health checked; real `fcc-claude -p` model/account path remains unverified |
| Freebuff SDK adapter | **Implemented; live account unverified** | Offline SDK fixture tests and locked dependency tree; needs Node >= 18, SDK package and `CODEBUFF_API_KEY`; CLI-only mode is recognized |
| DO.IT desktop companion | **Manual handoff only in main** | No inbound API; hub prints a phrase for the user to give DO.IT. PR #39 adds an unmerged client/API contract only |
| SQLite execution, history and recovery | **Implemented and verified** | Schema v3, migrations, transactions, WAL, private permissions, retention limits, no-replay recovery |
| DAG workflows and approved parallel scheduling | **Implemented and verified on POSIX** | Serial foreground DAG, policy v1/v2/v3, workspace contention retries, provider failover before launch; no automatic replay after process launch |
| Workflow cancellation, watch and resume | **Implemented and verified** | Cooperative marker; no arbitrary PID signal; resume requires reviewed side effects |
| Workspace locks | **POSIX implemented and tested** | Shared ancestor/exclusive target flock; inherited FDs for provider crash containment; not a sandbox; Windows unsupported |
| Artifact transfer and deterministic verification | **Implemented and verified** | Direct-dependency scope, HMAC, SHA-256, sensitivity/secret rejection, 7-day expiry, symlink/hardlink checks; logical SQLite deletion only |
| Independent model review | **Experimental / disabled** | Bubblewrap/prlimit/memfd sandbox and deterministic inconclusive fixture; review evidence table and parser exist, but policy execution and artifact publication reject any non-disabled review setting; no provider adapter is enabled |
| Stack lifecycle | **Implemented; stand-in verified** | FCC/OpenJarvis/DO.IT startup, health probes, ownership, logs, down; live DO.IT and real FCC startup untested; Windows/macOS process identity unverified |
| Provider readiness states | **Partial** | Current labels: `ready`, `CLI only`, `reachable (unverified)`, `degraded`, `manual handoff`, `not detected`. No separate authenticated or inference-verified state |
| Model selection | **Partial** | Validated ids and live Ollama `/api/tags`; other engines keep their own configuration; selected models add `-m` to OpenJarvis plans |
| Metrics and diagnostics | **Implemented and verified** | Read-only metrics, JSON doctor checks, structured service details; metrics are aggregate and do not prove correctness |
| Jarvis graphical dashboard | **Not in main; unmerged PR #39** | PR #39 has authenticated literal-loopback API v1, bundled HTML/CSS/JS, ephemeral sessions/turns, local Ollama NDJSON chat, Python/Node companion clients and DO.IT client contract. 21 focused tests pass, 1 browser test skipped locally; hosted browser job passed |
| Omega provider | **Not in main; unmerged draft PR #38** | Explicit-only foreground adapter with binary/spec env configuration, config fingerprint recheck, no automatic routing/fallback/workflows/background. 13 Omega fixture tests pass under umask 022; 7 fail under umask 002 due fixture permissions |
| Research with citations | **Absent** | No retrieval service, source capture, citation verification or citation persistence in main or open PRs; chat is not source-grounded |
| Shared persistent memory | **Absent** | Only preferences, task/workflow metadata, verified artifacts and review evidence are persisted. There is no cross-client user/project memory store; OpenJarvis memory is separate |
| Authorized computer use | **Absent** | No screen, mouse, keyboard, browser-control, application-control or permission-scoped filesystem execution layer in main. Only coding providers' own tools and manual DO.IT handoff exist |
| Autonomous task execution | **Partial / bounded** | Approved foreground runs and POSIX background OpenJarvis queue; no scheduler/cron/event triggers, cross-provider background execution, autonomous goal execution loop or durable running-task replay |
| PR #40 product vision | **Unmerged documentation only** | README changes describe local-first layer, DO.IT/Jarvis vision and permission-scoped computer use; no implementation claims |

## 5. Provider contracts

| Provider id | Mode | Readiness signal in main | Current honest label | Live inference verified in main? |
| --- | --- | --- | --- | --- |
| `openjarvis` | headless | `jarvis` executable on PATH; background also requires POSIX `waitid`/`WNOWAIT` | `ready` when executable found | No (fixture/model checks only in this audit) |
| `claude_code_fcc` | headless | `fcc-claude` and `claude` on PATH plus configured local FCC health URL | `reachable (unverified)` | No; proxy health only |
| `freebuff` | sdk (interactive CLI recognized separately) | `node` on PATH, `CODEBUFF_API_KEY`, installed `@codebuff/sdk/package.json`; interactive recommendation can use `freebuff` CLI | `ready`, `degraded` (Node < 18), `CLI only`, or `not detected` | No; offline SDK fixtures only |
| `desktop_assistant` | handoff | No external readiness signal | `manual handoff` | Not applicable; no inbound API |
| `review` | internal review only | Linux POSIX + `bwrap` + `prlimit` presence and `JARVIS_HUB_REVIEW_BINARY` for capability status | Not user-selectable; review policy disabled | No; deterministic inconclusive fixture only |
| `omega` (PR #38) | headless | Absolute non-group/world-writable `JARVIS_HUB_OMEGA_BINARY` and `.json` spec, executable/spec fingerprint | Explicit manual selection only in branch | No; synthetic executable fixtures only |

Provider contracts currently separate readiness from execution authority:
routing weights never grant permission; launch requires explicit approval in
CLI/MCP and `JARVIS_HUB_ALLOW_RUN=1` for MCP. The missing part is a full
readiness state machine that distinguishes installed, configured, reachable,
authenticated, inference-verified, degraded and unavailable, with a verification
event recorded only after a real successful run.

## 6. Execution, policy and safety controls present

- CLI `run` and workflow steps ask for confirmation unless an explicit approved
  flow supplies authorization; an EOF or cancellation refuses.
- MCP launch and service tools require `confirm: true` **and**
  `JARVIS_HUB_ALLOW_RUN=1`. Task results record real task ids and bounded output.
- Commands are argv lists, never shell strings; prompts beginning with `-` are
  separated with `--`. Child processes receive a minimal environment.
- Foreground runs are bounded by timeout and output limits and clean up the
  POSIX process group. Provider text never supplies commands or change policy.
- Policy workflows validate the complete graph, providers, categories,
  directories, executable identities and canonical scope fingerprint before
  launch; modified scope or policy stops execution. Only `provider_unavailable`
  before process creation can trigger explicit fallback; no post-launch replay.
- POSIX workspace locks coordinate overlapping working-directory use between
  cooperating hub processes; inherited descriptors extend exclusion through
  provider processes. Locks cannot confine writes or stop unrelated writers.
- SQLite writes use transactions and WAL; private directory/file permissions
  are enforced; ownership probes prevent a live run from being misreported as
  interrupted. Started background work is never replayed.
- Sensitive keyword or classifier signals cannot be lowered by the model;
  sensitive tasks select local-only handling and are refused for hosted manual
  selection. Keyword sensitivity detection is imperfect and documented.
- Artifact transfer requires direct dependency, successful producer, verified
  hash, owner checks, bounded size, UTF-8 and no secret/sensitivity hit. Review
  inputs are sealed memfd files inside a read-only Bubblewrap namespace with
  network disabled and bounded CPU/memory/output; unsupported hosts fail closed.
- Stack health probes use loopback-only URLs, ignore proxies/redirects, and only
  stop processes recorded as started by the hub. Linux checks boot ID, process
  group and start ticks. Live FCC and DO.IT startup remain unverified.
- Doctor never prints secret values. Config backups and private file modes are
  created by the installer (`config.toml.pre-ecosystem.bak`,
  `system_prompt.md.pre-ecosystem.bak`).

## 7. Storage and data flow

SQLite schema version 3 lives at `$JARVIS_HUB_HOME/ecosystem.db` (default
`~/.jarvis-hub/ecosystem.db`):

- `tasks` (foreground/background, state, priority 0-9, timeout, exit code,
  failure class, workflow link), `task_attempts`, `task_payloads` (only explicit
  durable opt-in), `approval_bindings`, `execution_ownership`;
- `workflows`, `workflow_steps`, `workflow_dependencies`;
- `workflow_artifacts` (private HMAC/SHA-256 content with expiry);
- `review_evidence` (guarded experimental evidence metadata);
- `runtime_events` (bounded 2,000 events), `schema_migrations`,
  `legacy_imports`.

Legacy `tasks.json`, `history.json`, `payloads.json` and `workflows.json` are
validated and imported with markers; original files are retained and warnings
apply. Checkpoints are bound with the local HMAC key `workflows.key`. Pruning is
bounded by task kind, workflow count and event count. SQLite deletion is logical
and does not guarantee physical erasure from WAL pages or storage media.

## 8. Native OpenJarvis integration

- `jarvis-hub install-openjarvis` reads `~/.openjarvis/config.toml`, keeps a
  backup, merges existing MCP servers into `~/.openjarvis/ecosystem-mcp.json`,
  adds the `ecosystem` stdio server (`jarvis-hub mcp`), enables 16 tool names,
  sets `[tools.mcp] enabled = true` and `[agent] default_agent = "native_react"`,
  and writes a marked prompt override under
  `~/.openjarvis/agents/native_react/system_prompt.md`.
- `jarvis-hub install-launcher` installs a thin `~/.local/bin/jarvis` wrapper
  that records the real executable, prints `jarvis-hub overview` on bare
  `jarvis`, handles Ecosystem slash commands deterministically through
  `jarvis-hub command`, and passes other commands to real OpenJarvis.
- The wrapper loads `openjarvis.cli.chat_cmd` and replaces its input reader
  hook to intercept slash commands before sending them to the model; it starts
  native chat with `--tools ecosystem_command,platform_delegate,platform_run`.
- OpenJarvis source files are not edited, but the launcher uses an internal
  hook and the config editor is line-oriented rather than a full TOML parser.

## 9. Confirmed defects and risks on main

These are code-level findings from this audit. They do not change the test
result above; they explain where work is needed next.

1. **Partial installer writes before refusing an unmanaged prompt (medium).**
   `openjarvis_integration.install()` writes `ecosystem-mcp.json` and replaces
   `config.toml` before checking whether an existing `system_prompt.md` is
   unmanaged. Without `--force`, the function then raises, leaving the config
   modified while the prompt is unchanged. Validate prompt ownership before
   writing any file, or roll back atomically.
2. **Queued background task with an invalid workspace can remain queued forever
   (medium).** `db.claim_next_queued_task()` skips rows whose saved `cwd` is
   invalid or missing, but nothing moves such rows to `blocked`. They keep
   consuming the 32-entry durable queue until operator intervention.
3. **Policy v1/v2 rejects OpenJarvis plans when a model is selected (medium).**
   `providers._openjarvis_plan()` adds `-m <model>` when `/models use` is set,
   while `policy.scope()` for versions 1 and 2 requires argv to equal exactly
   `["jarvis", "ask", prompt]`. Version 3 checks capabilities/scopes rather than
   that exact argv. Model selection therefore breaks reviewed v1/v2 workflows.
4. **Review policy surface is partially wired but deliberately unreachable
   (medium, fail-closed debt).** `policy.load()` accepts `review` and
   `fallback_providers`, `review.py` has `run_review()` and
   `artifacts.py` has `_run_review_for_producer()`, but `policy.scope()` and
   `publish_for_dependents()` reject any non-disabled review setting.
   `providers._review_ready()` only checks `bwrap`/`prlimit` presence rather
   than running the actual namespace probe. Keep this path explicitly disabled
   or finish and test one contract; do not leave two partial policies.
5. **Freebuff Node version is diagnostic only (medium).** `sdk_ready()` accepts
   any `node` on PATH; Node 12 is marked `degraded` in `ecosystem.py`/`doctor`,
   but `build_plan("freebuff")` and MCP `platform_run` do not refuse an
   unsupported Node major before launch. Enforce the minimum at readiness or
   execution time.
6. **Overview review-evidence count is capped at 20 (low).** `overview()` reports
   `len(_review_rows(None))`, while `_review_rows()` uses `LIMIT 20`; when more
   than 20 rows exist the overview undercounts them.
7. **Installer reads/writes config with fragile edges (low).** `_read_text()`
   only raises for `path.is_symlink() and not path.is_file()`, so a symlink to
   a regular config is accepted and `_atomic_write()` replaces the symlink path
   with a regular file. Line-based TOML editing does not model full TOML
   syntax. Backups are created once per name and are not refreshed on later
   installs.
8. **MCP slash commands can change local settings without the confirmation gate
   used for launches (low/medium governance).** `ecosystem_command` can run
   `/settings set`, `/projects add/use/remove`, `/agents use` and `/models use`
   while only service start/stop returns an approval prompt. A model influenced
   by untrusted text can change the active provider, model or workspace without
   a separate user confirmation.
9. **Launcher depends on a private OpenJarvis hook (medium maintenance risk).**
   `openjarvis_launcher.py` imports `openjarvis.cli.chat_cmd` and replaces
   `_read_input`. An OpenJarvis refactor can break the native launcher even
   though no OpenJarvis files are modified.
10. **Windows/macOS behavior is only partially evidenced (risk, not a test
    failure).** POSIX locks/supervisor/cancellation have Linux evidence; hosted
    CI runs only a subset of portable checkpoint tests on Windows/macOS. Stack
    ownership identity checks are Linux-specific and Windows PID liveness uses
    a tasklist substring check.

## 10. Stale or overlapping documentation

- `README.md` still claims **509** Python tests in the release verification
  note; the current `main` suite is **512**, and PR #39 reports 533 on its
  branch.
- `docs/engineering/AUDIT.md` describes an old baseline (`eebb9c9`, 130 tests,
  no CI or docs); all of those statements are historical now.
- `docs/engineering/BRANCH_CONSOLIDATION_AUDIT.md` describes 24 branches and an
  old `codex/sandbox-fixture-review` head; there are now 29 non-main branches,
  and the listed "valuable missing" features are merged/guarded on main except
  the Antigravity experiment and current open PRs.
- `docs/engineering/SAFE_CONSOLIDATION_2026-12-19.md` says GitHub Actions had
  not reported a run; CI has since run and main run `50416179477` succeeded,
  though billing now blocks new runs.
- `docs/engineering/REVIEW_SANDBOX.md` and `SECURITY_REVIEW.md` describe review
  as fixture-only and not wired; source on main also contains guarded
  `run_review`/review-policy fields from PR #34 that are intentionally refused.
  Docs should explicitly describe the disabled fields or the code should remove
  them.
- `DEVELOPMENT_STATUS.md` and `docs/engineering/AUTONOMOUS_PROGRESS.md` are
  chronological logs; the latest autonomy checkpoint includes the 512-test
  result, while `DEVELOPMENT_STATUS.md` ends before the dashboard/Omega work.

## 11. Repositories and scope boundaries

- This repository does not modify OpenJarvis, DesktopAssistant/DO.IT, FCC or
  Freebuff source. DO.IT and OpenJarvis live in separate repositories.
- PR #38 (Omega) and PR #39 (dashboard) are validated branches, not main
  behavior. They must not be treated as shipped until merged with passing
  hosted checks and live smoke evidence.
- No release tag or published package was created by this audit.
