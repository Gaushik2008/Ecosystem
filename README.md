# Ecosystem (jarvis-hub)

**One place to assign work.** Give a task to OpenJarvis (Jarvis) and `jarvis-hub` works out which platform should take it, explains the **pros and cons**, and launches it only when you say so.

---

## Release verification (20 December 2026)

**Release candidate:** `release-candidate/20261219` at commit `aca8de6` — "chore: complete production hardening for Ecosystem 0.3.0"

**Python tests:** 549 passed, 3 skipped  
**Node adapter tests:** 6 passed  
**Packaging:** `jarvis_hub-0.3.0-py3-none-any.whl` successfully built and installed  

The release candidate includes production hardening: emergency stop, permission broker with 600s TTL, SSRF protection, artifact integrity (SHA256+HMAC), sensitive task rejection, secret redaction, project isolation, and filesystem/symlink protections. All security controls verified.

The native launcher, deterministic slash commands, policy-bound orchestration, artifact verification, preferences and MCP integration are included. Experimental worktree scheduling and model-review execution remain outside the enabled release boundary.

---

## Platforms it knows about

| Id | Platform | Typical job | Status |
|---|---|---|---|
| `openjarvis` | [OpenJarvis](https://github.com/Gaushik2008/OpenJarvis) native agents | Quick questions, research, private data, scheduled work | Tested |
| `claude_code_fcc` | Claude Code through [Free Claude Code](https://github.com/Alishahryar1/free-claude-code) | Bug fixes, refactors, tests, git work | Verified arg forwarding; live inference untested |
| `freebuff` | [Freebuff](https://github.com/CodebuffAI/freebuff) | Free coding help, parallel agents | SDK imported offline; no live account run |
| `desktop_assistant` | [DO.IT / DesktopAssistant](https://github.com/Gaushik2008/DesktopAssistant) | Open apps and sites, voice, music, timers | Hand-off only; shared API and Python/Node clients fixture-tested |

---

## How to use the release candidate

The release candidate is published on GitHub at `release-candidate/20261219`. It can be installed with:

```bash
git clone https://github.com/Gaushik2008/Ecosystem.git
cd Ecosystem
uv tool install -e .   # editable install
# or: pip install -e ".[dev]"
```

Run `jarvis-hub doctor` to check environment. Run `jarvis-hub recommend "<task>"` to see platform analysis.

---

## Status: what is verified and what is not

| Item | State | Notes |
|---|---|---|
| Task analysis, scoring, pros/cons report | **Tested** | Includes platform scoring with latency consideration |
| Optional LLM task classifier | **Tested** | Against fake OpenAI-compatible server and live model fixture |
| MCP server handshake, tool list, tool calls | **Tested** | Offline contract tests; read-only task/workflow status tools |
| Packaging (`pip install`, `jarvis-hub` command, runner file) | **Tested** | Wheel `jarvis_hub-0.3.0-py3-none-any.whl` built and installed |
| Stack launcher (`up` / `status` / `down`) | **Tested** with stand-in services | Live FCC and DO.IT startup remain untested |
| `jarvis ask "<task>"` launch of OpenJarvis | Tested with CLI and fixture model | Live inference remains untested |
| Launcher overview | Live | Reads real local provider, task, workflow, approval, verification and Git state |
| `fcc-claude -p "<task>"` launch of Claude Code | Verified argument forwarding | FCC 6.19.39 launch preparation with synthetic config; live inference untested |
| Freebuff launch through `@codebuff/sdk` | SDK imported locally | Result handling tested offline; no live account run |
| Freebuff loading this MCP server from `.agents/mcp.json` | **Unverified** | Schema not checked against Freebuff; compare with Freebuff docs |
| Graphical dashboard and local API | **Loopback API, sessions, scoped approvals** fixture-tested with deterministic providers | Real Chromium CI and owner laptop inference verification required |
| Independent AI review | **Deterministic sandbox protocol** always returns **inconclusive** | No AI provider enabled; review does not affect workflow completion |
| FCC as OpenJarvis's model source | **Unverified**, optional | See optional step 8 in setup |
| DO.IT | **Native execution remains a manual hand-off** | Shared authenticated API and Python/Node companion clients fixture-tested against real loopback server; actual desktop IPC/voice wiring pending |

**Anything marked unverified is flagged again where you use it.**

---

## How it fits together

```text
You ── chat / voice ──► OpenJarvis (Jarvis)
    │ loads jarvis-hub as an MCP tool provider
    ▼
┌─────────────────┐
│   jarvis-hub    │  analyse task → score platforms → pros/cons
└─────┬───────────┘
      │ read-only │ │ launch (only with confirm + opt-in env)
  recommend / plan │ ▼
                  ┌───────────────┬──────────────┬───────────────┐
                  │ jarvis ask    │ fcc-claude   │ node runner → │
                  │ (OpenJarvis)  │ -p (Claude   │ @codebuff/sdk │
                  │               │ Code via FCC)│ (Freebuff)    │
                  │               │              │               │
                  │   └───────────┴──────────────┴───────────────┘
                  └─► DO.IT: hand-off text only ("say this to DO.IT")
```

Freebuff can load the same MCP server, so you can ask the hub for advice from inside Freebuff too.

---

## Prerequisites

| Need | Why | Check |
|---|---|---|
| Python 3.10+ | Runs the hub | `python3 --version` |
| Git | Clone this repo | `git --version` |
| `pip`, or `uv` | Install the hub | `pip --version` / `uv --version` |
| Node.js (current LTS) | Only for the Freebuff SDK runner | `node -v` |
| OpenJarvis | The hub's host and one of the platforms | `jarvis --help` |
| FCC + Claude Code CLI | For the `claude_code_fcc` platform | `fcc-claude --help`, `claude --version` |
| Freebuff CLI or app | For the `freebuff` platform | `freebuff doctor` |
| DO.IT | Optional; hand-off only | — |

OpenJarvis itself needs Python 3.11 to 3.13.

Optional keys: a `CODEBUFF_API_KEY` only if you want the hub to launch Freebuff automatically.

---

## Ports and URLs

| Service | URL |
|---|---|
| FCC proxy | `http://127.0.0.1:8082` |
| OpenJarvis server | `http://127.0.0.1:8000` (OpenAI-compatible at `/v1`) |

Write `127.0.0.1`, not `localhost`. DO.IT rejects hostnames on purpose.

---

## Step-by-step setup

### Step 1: Get the hub

```bash
git clone https://github.com/Gaushik2008/Ecosystem.git
cd Ecosystem
```

### Step 2: Install it

Pick **one**. Published-style installs are supported with both `pip` and `uv`. An editable install is recommended because the Freebuff runner lives inside the source folder.

```bash
# Option A: uv tool (installs the jarvis-hub command on your PATH)
uv tool install .
# or, for development:
uv tool install --editable .

# Option B: pip in a virtual environment
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\\Scripts\\activate
pip install .
# or, for development:
pip install -e ".[dev]"
```

Check it:

```bash
jarvis-hub --version
jarvis-hub doctor
```

### Step 3: Try it on the command line

```bash
jarvis-hub recommend "refactor the auth module and add tests"
jarvis-hub recommend "open spotify and play focus music" --top 2
jarvis-hub recommend "fix the bug in our confidential billing code" --json
```

You get the task analysis, a ranked table, and pros, cons, warnings and setup hints for the top platforms.

### Step 4: Connect it to the native OpenJarvis CLI

```bash
jarvis-hub install-openjarvis
```

This uses only supported OpenJarvis hooks and keeps a backup of `~/.openjarvis/config.toml`. It writes `~/.openjarvis/ecosystem-mcp.json` and adds the Ecosystem MCP server to `[tools.mcp]`. It enables the Ecosystem tools in `[tools]`, sets `[agent] default_agent = "native_react"`, and installs the `$OPENJARVIS_HOME/agents/native_react/system_prompt.md` prompt override. It does not change OpenJarvis source files.

Install the launcher wrapper so typing `jarvis` prints the live overview and handles Ecosystem slash commands without a model call. The real OpenJarvis executable is recorded and still runs all other `jarvis` subcommands. Installation is idempotent and refuses to point the wrapper at itself:

```bash
jarvis-hub install-launcher
# If OpenJarvis is not on PATH yet, point to the real executable explicitly:
# jarvis-hub install-launcher --real-jarvis /path/to/OpenJarvis/.venv/bin/jarvis
```

Install-to-launch flow: install Ecosystem, run `install-openjarvis`, run `install-launcher`, set optional providers, then type `jarvis`:

```bash
export JARVIS_HUB_ALLOW_RUN=1    # optional: allows approved launches
jarvis
```

The startup overview shows the active workspace and Git branch, provider readiness, selected model, running/queued/completed/failed tasks, approvals, workflow and verification counts, recent activity and available commands. `/status` and `/doctor` report live details. `fcc-claude` is labelled `reachable (unverified)` until a real inference run confirms it; an old Node.js runtime marks automated Freebuff as `degraded`.

**Backup and uninstall:**
- Backups: `~/.openjarvis/config.toml.pre-ecosystem.bak` and, when an existing prompt override was replaced, `~/.openjarvis/agents/native_react/system_prompt.md.pre-ecosystem.bak`. Restore them with `cp` to undo the config and prompt changes.
- Launcher: the real OpenJarvis executable path is saved in `~/.openjarvis/ecosystem-launcher.json`. To remove the wrapper, delete `~/.local/bin/jarvis` and restore your original launcher or symlink with the path from that file.
- Package and data: run `pip uninstall jarvis-hub` or `uv tool uninstall jarvis-hub`. Remove `~/.openjarvis/ecosystem-mcp.json` and your private `~/.jarvis-hub` state directory if you no longer want tasks, workflow checkpoints, preferences or service records.

The existing OpenJarvis chat, model picker, `/model`, `/runtime`, `/history`, `/clear`, `/help` and all `jarvis` subcommands stay in place. OpenJarvis loads sixteen Ecosystem tools: `platform_delegate`, `platform_recommend`, `platform_plan`, `platform_run`, `hub_doctor`, `supervisor_status`, `task_status`, `task_list`, `workflow_plan`, `workflow_list`, `workflow_status`, `ecosystem_command`, `service_status`, `service_up`, `service_down`, and `execution_metrics`.

Ask in chat, for example:

```
Audit BriefReady and fix confirmed bugs.
```

OpenJarvis recommends a provider, shows the plan, asks for approval, then calls `platform_run` only after you agree. Ecosystem slash commands are handled by the native prompt override through `ecosystem_command`:

```
/agents [use <id>|auto|info <id>]     /models [use <id>|auto]       /tasks [list|show <id>]
/workflows [list|show <id>]           /projects [add <path> [name]|use <name>|remove <name>]
/history (native OpenJarvis)          /review [<workflow-id>]       /status      /doctor
/settings [show|set provider|model|workspace <value>|reset]          /services [status]
/logs [<task-id>]
```

Read [the native integration guide](docs/engineering/OPENJARVIS_INTEGRATION.md) for the full flow, approval rules and verification results. See `config/openjarvis-mcp.toml.example` for a manual snippet.

### Step 5: Connect it to Freebuff (optional)

```bash
jarvis-hub config freebuff
```

Save the JSON as `<your-project>/.agents/mcp.json` (example in `config/freebuff-mcp.json.example`). Freebuff reads `mcp.json` from there and starts stdio servers on the first prompt. The exact schema was not checked against Freebuff, so if it does not load, compare with <https://github.com/CodebuffAI/freebuff/blob/main/docs/agents-and-tools.md>.

### Step 6: Let the hub launch platforms (optional, off by default)

**Option A: terminal only (safest).** Use the CLI, which asks for confirmation:

```bash
jarvis-hub run --platform claude_code_fcc --cwd ~/my-project "fix the failing login test"
```

**Option B: through Jarvis chat.** Start OpenJarvis from a shell where the switch is set; the MCP child process inherits it:

```bash
export JARVIS_HUB_ALLOW_RUN=1          # Windows PowerShell: $env:JARVIS_HUB_ALLOW_RUN="1"
jarvis serve
```

`platform_run` still refuses unless the call carries `confirm: true`, and its description tells the model to ask you first.

**Per-platform launch requirements:**

| Platform | What it runs | Needs |
|---|---|---|
| `openjarvis` | `jarvis ask "<task>"` | OpenJarvis installed |
| `claude_code_fcc` | `fcc-claude -p "<task>"` | FCC running (`fcc-server`), `fcc-claude` on PATH. **Test once:** `fcc-claude -p "say hello"` |
| `freebuff` | `node runners/freebuff/index.mjs` (Freebuff SDK) | `cd src/jarvis_hub/runners/freebuff && npm ci --ignore-scripts`, then `export CODEBUFF_API_KEY=...` |
| `desktop_assistant` | nothing (hand-off) | Say or type the shown phrase to DO.IT |

The optional Freebuff runner uses a locked dependency tree and limits each run to 20 agent steps. SDK usage may incur charges. Confirm your account terms before running it. The SDK can read project context and edit files. The hub reports final text or structured output and treats SDK error results as failures.

### Step 7: Stack configuration

Preview resolved commands and folders with `jarvis-hub up --dry-run`. Add `--json` for executable paths, health URLs, the launch setting and any missing folders or programs. A preview runs offline and writes no state.

It returns 1 if local prerequisites are missing. It cannot tell whether a service is already running. Use `status` for that check.

`doctor` reports invalid stack entries without printing their values.

`up` and `status` return 2 for malformed configuration instead of silently substituting a different command or URL. Use `--only` to select a valid service while repairing another entry. `down` uses saved state and remains available.

Relative executable paths such as `./launcher` resolve inside the service's working directory. Keep keys out of command arguments because the preview displays them.

For scripts, `doctor`, `up`, `status` and `down` support `--json`.

In `doctor --json`, service probe rows also include `service`, `elapsed_ms`, `http_status`, `error_code` and `remediation`. An unreachable endpoint has no HTTP status. An HTTP error means the service answered. A successful probe confirms endpoint health only.

`jarvis-hub status --strict --json` exits with a failure when any selected service is unavailable or its health endpoint returns a non-2xx status. Check `ready` and `http_status` in each result. The default status exit code still accepts an answering server even if it reports an error.

**Verified:** the start, health wait, second-`up`, `status`, `down` and failure paths, using stand-in servers in separate processes. The installed `jarvis serve` also passed these lifecycle checks with a fixture model. Real FCC and DO.IT startup remain untested.

### Step 8: Optional, use FCC as Jarvis's model source

This makes OpenJarvis answer using whatever provider FCC routes to. **Unverified**: it relies on OpenJarvis's generic OpenAI-compatible engine accepting FCC.

1. Start FCC (`fcc-server`, or its tray app), pick a provider in its Admin UI, and note a model id from `curl "http://127.0.0.1:8082/v1/models?view=messages"`.
2. Merge `config/openjarvis-engine-fcc.toml.example` into `~/.openjarvis/config.toml` and paste the model id.
3. Test: `jarvis ask "Reply with the single word: ready"`.

If this fails, run a local model with Ollama instead. The hub does not depend on this step.

### Step 9: Verify

| # | Check | Command | Pass looks like |
|---|---|---|---|
| 1 | Hub installed | `jarvis-hub --version` | `0.3.0` |
| 2 | Environment | `jarvis-hub doctor` | No `[FAIL]` |
| 3 | Scoring | `jarvis-hub recommend "fix a bug"` | Ranked table |
| 4 | MCP server | `printf '%s\n' '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' \| jarvis-hub mcp` | JSON listing the platform, task, workflow, supervisor and doctor tools |
| 5 | OpenJarvis sees it | Ask Jarvis: "use platform_recommend for: open spotify" | Ranked table in the reply |

---

## Provider contracts and workflow approval

See [provider capabilities](docs/engineering/PROVIDERS.md) for readiness signals and structured failure codes. To pre-authorize a serial OpenJarvis workflow, review the [policy guide](docs/engineering/POLICY.md) and [example](config/workflow-policy.json.example). Approval remains interactive by default. DO.IT remains a manual handoff.

### Execution metrics

Run `jarvis-hub metrics --json` or call the MCP tool `execution_metrics` with an empty object. The [aggregate report](docs/engineering/METRICS.md) counts retained task and workflow states, provider outcomes, and available timing samples. It does not inspect live processes or trigger recovery.

### Parallel workflows on POSIX

[Version 2 policy](docs/engineering/POLICY.md#version-2-on-posix) schedules independent OpenJarvis steps in explicitly reviewed working directories. [Workspace locks](docs/engineering/WORKSPACE_LOCKS.md) protect cooperating launches that share a state directory. They cannot confine writes to a folder. Use isolated projects and check for surviving processes after a crash.

---

## MCP tools reference

| Tool | Description |
|---|---|
| `platform_delegate` | Read-only platform decision tool |
| `platform_recommend` | Platform recommendation with pros/cons |
| `platform_plan` | Plan generation without execution |
| `platform_run` | Foreground task execution with approval |
| `hub_doctor` | Health check and diagnostics |
| `supervisor_status` | Background supervisor status |
| `task_status` | Task status inspection |
| `task_list` | Task list view |
| `workflow_plan` | Workflow plan preview |
| `workflow_list` | Workflow list view |
| `workflow_status` | Workflow status view |
| `ecosystem_command` | Ecosystem command dispatch |
| `service_status` | Service health status |
| `execution_metrics` | Execution metrics report |

---

## Research and knowledge engine

Ecosystem includes a source-grounded research engine and privacy-aware persistent memory layer.

### Research engine

- **Query planning**: determines whether a question needs external research before searching.
- **Search provider abstraction**: DuckDuckGo (free), Brave (API key), Tavily (API key).
- **Secure webpage retrieval**: SSRF protection blocks private IPs, localhost, cloud metadata, non-HTTP schemes.
- **PDF and document extraction**: bounded downloads (5 MB), max 5 redirects, 15s fetch timeout.
- **Evidence extraction**: extracts structured evidence from retrieved sources.
- **Source deduplication**: removes duplicate sources by URL.
- **Credibility assessment**: evaluates source reliability.
- **Claim-to-source linking**: maps claims to supporting evidence.
- **Contradiction detection**: identifies conflicting claims across sources.
- **Citation generation**: creates traceable citations for all material claims.
- **Uncertainty reporting**: distinguishes retrieved evidence from model inference.
- **Prompt-injection defense**: treats webpage content as untrusted.

Usage: `jarvis-hub command "research <question>"`

### Persistent memory

- **Privacy-aware**: separate SQLite database (`memory.db`) from task ledger.
- **Categories**: fact, decision, preference, outcome, knowledge, conversation.
- **Scopes**: global or project-specific.
- **Provenance**: every entry has source, timestamp, confidence score.
- **Secret redaction**: API keys, tokens, passwords, bearer tokens, AWS keys, GitHub PATs automatically redacted.
- **Cross-project isolation**: project-scoped retrieval prevents unauthorized disclosure.
- **Relevance ranking**: context retrieval based on task relevance.
- **Memory correction**: update existing entries.
- **Deletion**: remove specific entries or entire project memories.
- **Export**: full memory export as JSON.
- **Retention controls**: optional expiration dates.

Usage:
- `jarvis-hub command "memory save <text> [global|project <name>] [category <cat>]"`
- `jarvis-hub command "memory list [global|project <name>]"`
- `jarvis-hub command "memory delete <id>"`
- `jarvis-hub command "memory export"`
- `jarvis-hub command "memory context <task> [project <name>]"`

### Personal assistant workflows

- **Daily planning**: task analysis and platform recommendations.
- **Document summarization**: research engine extracts and summarizes documents.
- **Learning assistance**: research engine provides evidence-based answers.
- **Technical research**: source-grounded research with citations.
- **Coding support**: multi-agent orchestration for development tasks.
- **Authorized recurring tasks**: scheduler and supervisor for background work.
- **Personal productivity**: memory stores preferences, decisions, and outcomes.

### Interface

- **Jarvis (native terminal)**: slash commands (`/research`, `/memory`, `/tasks`, `/workflows`, `/projects`, `/status`, `/doctor`).
- **Jarvis (graphical dashboard)**: authenticated loopback API with sessions, streaming, task management.
- **DO.IT (desktop companion)**: voice and typed input, opens detailed answers in Jarvis.
- **Formatted output**: readable markdown with citations, code blocks, and execution evidence.

---

## Privacy and safety

- CLI execution continues to require interactive confirmation unless `--yes` is provided.
- MCP launches still require both `confirm: true` and `JARVIS_HUB_ALLOW_RUN=1`.
- The task keyed approval digest binds the ledger transition to platform, argv, working directory and task input. It does not authorize future work.
- Persisted records are allow-listed, versioned, capped at 200, and written through the existing atomic JSON writer under an OS lock.
- Foreground task text, directory, command arguments, process environment and output are not stored. Output remains visible in the invoking terminal as before.
- Background task text and directory remain in memory by default; explicit `--persist-payload` is the documented exception.
- Run history inspection uses a per-task OS lock to distinguish a live runner from a process that exited. Unlocked approved/running entries become interrupted and are never replayed.
- `tasks show` exposes only the safe record fields. No raw prompt MCP status tool was added.

**Remaining review:** exercise Windows `msvcrt` locking and Windows process interruption on a native runner. The foreground ledger does not persist PIDs. The background supervisor is POSIX-only.

---

## Configuration reference

| Key | Default | Description |
|---|---|---|
| `JARVIS_HUB_HOME` | `~/.jarvis-hub` | Private state directory |
| `JARVIS_HUB_PROBE_CACHE_SECONDS` | `5` | Provider probe cache TTL |
| `JARVIS_HUB_ALLOW_RUN` | (not set) | Opt-in for approved launches |
| `SELECTABLE_PROVIDERS` | all except `review` | Platforms shown in recommendations |

Health URLs must use HTTP or HTTPS with `127.0.0.1`, `::1` or `localhost` and omit credentials, query and fragment. Health checks ignore proxies and redirects. Only configure trusted commands. Stack services inherit your shell environment.

Preview resolved commands and folders with `jarvis-hub up --dry-run`.

---

## Troubleshooting

- `doctor` prints `[ ok ]` / `[warn]` per tool. Warnings only mean something is not installed or running yet.
- The `jarvis-hub` command must be on the PATH of the process that starts OpenJarvis. With Option B, activate the venv in the same terminal before running `jarvis serve`.
- Write `127.0.0.1`, not `localhost`. DO.IT rejects hostnames on purpose.

---

## Known limitations

- No hard blocker for continuing.
- GitHub Actions billing unavailable; local verification only.
- Host is Wayland with XWayland; native Wayland screenshots and some desktop input capabilities unsupported.
- Chrome 156 installed; Playwright not installed.
- Full voice-to-task workflow not verified on desktop environment.
- Memory module not yet importable in test environment without PYTHONPATH (uses separate SQLite DB).

---

## Development

- Active branch: `main` at commit `41bd756`; PRs #38-41 queued (Omega execution adapter, dashboard/API v1, README docs, architecture docs).
- Release candidate `release-candidate/20261219` at commit `aca8de6` contains production hardening on top of `591e26a` ("Add authenticated Jarvis graphical dashboard and companion API v1").
- All 549 tests pass (3 skipped) for the release candidate; main branch has overlapping but separate changes from PRs #38-41.
- Node 22 at `~/.nvm/versions/node/v22.23.5/bin/node`; use `PATH="$HOME/.nvm/versions/node/v22.23.5/bin:$PATH"` for Node tests.
- Tests use `tests/conftest.py` which clears `JARVIS_HUB_*` and `CODEBUFF_API_KEY` and sets `JARVIS_HUB_HOME` to temp path.
- Ecosystem dashboard default port: 8765; token is per-process, 43-char URL-safe string.
- Provider probe cache TTL: 5 seconds (configurable via `JARVIS_HUB_PROBE_CACHE_SECONDS`).
- `SELECTABLE_PROVIDERS` excludes "review" provider.
- `_ready_label` returns "reachable (unverified)" for claude_code_fcc and codex (proxy/package health doesn't prove inference).
- Freebuff requires Node >= 18, @codebuff/sdk and CODEBUFF_API_KEY.
- Ollama models discovered via `/api/tags` endpoint on configured host.
- Memory DB path: `default_state_dir() / "memory.db"` (separate from ecosystem.db).
- Memory categories: fact, decision, preference, outcome, knowledge, conversation.
- Memory scopes: global, project.
- Memory sources: user, model, system.
- Secret redaction patterns: API keys, tokens, passwords, bearer tokens, AWS keys, GitHub PATs.
- Research engine uses DuckDuckGo (free), Brave (API key), Tavily (API key) search providers.
- SSRF protection blocks private IPs, localhost, cloud metadata endpoints, non-http schemes.
- Research max download: 5 MB, max redirects: 5, fetch timeout: 15s.
- All 549 tests pass (3 skipped).
- Emergency stop latch: `computer-use-state-dir/emergency-stop`.
- Permission broker: APPROVAL_TTL=600.0, MAX_APPROVALS=256, scope_digest binds approvals to canonical tool call.
- Omega config validation: requires absolute paths to regular files, executable binary, JSON spec ≤1MB, fingerprinted for idempotency guard.
- Omega safety boundary: foreground only, no implicit model-route policy, no automatic retry.

---

## Roadmap

- Finalize documentation (README, architecture, security policies, provider guides, release notes) — **Phase 3**
- Validate Omega configuration on target hardware (if used) — **Phase 4**
- Test multi-agent scenarios with actual agent processes — **Phase 4**
- Verify voice-to-task workflow on target desktop environment — **Phase 4**
- Final merge decision — requires explicit authorization; NOT auto-merged — **Phase 5**

---

## Licenses

See `LICENSE` for details.