# Ecosystem (jarvis-hub)

**Local-first agentic AI operating layer — one assistant, multiple agents, your existing computer.**

Ecosystem is designed to operate on top of the user's existing operating system (such as Ubuntu or Zorin OS). It is not a replacement kernel, Linux distribution, or bootable OS. No OS reinstallation is required.

## Product vision (target architecture)

DO.IT is the graphical desktop companion for voice and typed instructions. Jarvis is the unified graphical dashboard for conversations, research with clickable sources, coding, tasks, approvals and results. Both are intended to share the Ecosystem orchestration engine.

```mermaid
flowchart TD
    U[User] --> D[DO.IT desktop companion]
    U --> J[Jarvis dashboard]
    D --> E[Ecosystem intelligence layer]
    J --> E
    E --> P[Planning and permission enforcement]
    P --> A[AI provider routing]
    P --> C[Computer-use tools]
    A --> V[Verification]
    C --> V
    V --> J
    V --> D
```

The target computer-use layer covers the terminal, Chrome, desktop applications, screen and keyboard interaction, system information, and files or directories explicitly made accessible by the user. It should coordinate authorized workflows across applications and agents, including OpenJarvis, Ollama, FCC, Codex, Freebuff, Antigravity, permitted web assistants and optional Omega integration.

Access is permission-scoped, not unrestricted: consequential operations, external disclosure of private files, destructive actions, privileged commands, protected-branch merges and production deployments require appropriate authorization. Execution must be auditable, bounded and cancellable where supported.

The intended workflow is understand → plan → authorize → route → execute → verify → report. Research results should include verifiable citations when required; coding results should include diffs and test evidence.

**Implementation status:** This is the product direction, not a claim that full computer control, a graphical dashboard, direct DO.IT integration or all listed providers are already implemented. The current verified release is described below.

## Optional Nebius Token Factory reasoning

Use local Ollama for everyday chat and explicit memory recall; Nebius is
**disabled by default** and never an automatic fallback. Enable it only for
a potentially paid reasoning or validated review-only planning turn. The
dashboard, CLI and authenticated companion contract use per-request consent,
bounded completion tokens and persistent daily/monthly request allowances.
Cloud prompts do not include saved memory, prior turns or files; cloud turns do not trigger automatic memory extraction. Nebius plans
reuse the existing dependency validator and cannot execute any step.
Local provider execution and approval policies are unchanged.

```bash
jarvis-hub nebius status  # always local; no key or network call required
jarvis-hub evaluate       # 2,080 synthetic offline software contract checks
# After configuring a key/model and enabling the adapter:
jarvis-hub nebius models --approve
jarvis-hub nebius connect --approve
jarvis-hub nebius ask "List three risks of an in-memory queue" --approve --stream
jarvis-hub nebius plan "Implement pagination for a sample API" --approve --json
```

See [Nebius setup, cost/privacy boundaries and demo checklist](docs/engineering/NEBIUS_TOKEN_FACTORY.md)
and [Nebius integration guide](docs/NEBIUS_INTEGRATION.md).
The allowance is not a guaranteed dollar limit; live account inference must
be verified before presenting the integration as working with a real model.

## Local AI, profiles and usage

```bash
jarvis-hub profile                 # hybrid (default), hackathon or local
jarvis-hub local status --json     # hardware, Ollama state, recommendation
jarvis-hub local warmup            # load the recommended model into memory
jarvis-hub local unload            # release a loaded model
jarvis-hub costs [--json]          # local tokens + estimated cloud cost
```

Operating profiles keep the cloud boundary honest: `local` refuses hosted
inference before any request; `hackathon` allows only direct Nebius Token
Factory hosts; `hybrid` is local first with per-request consent. Usage and
estimated cost live in `model-usage.json`; the strict request allowance file
`nebius-budget.json` is unchanged. Configuration variables are listed in
[`.env.example`](.env.example).

## Documentation

- [Implementation audit](docs/IMPLEMENTATION_AUDIT.md)
- [Feature matrix](docs/FEATURE_MATRIX.md)
- [Development roadmap](docs/DEVELOPMENT_ROADMAP.md)
- [Verification report](docs/VERIFICATION_REPORT.md)
- [Hackathon readiness](docs/HACKATHON_READINESS.md)
- [Nebius integration](docs/NEBIUS_INTEGRATION.md) and [Token Factory notes](docs/engineering/NEBIUS_TOKEN_FACTORY.md)
- [Local AI guide](docs/LOCAL_AI.md)
- [Demo script](docs/DEMO_SCRIPT.md)
- [Judge Q&A](docs/JUDGE_QA.md)
- [Known limitations](docs/KNOWN_LIMITATIONS.md)
- [NOCA audit and lightweight integration](docs/NOCA_INTEGRATION.md)
- Guides: [one inference at a time](docs/guides/INFERENCE.md), [hardware checklist](docs/guides/HARDWARE_CHECKLIST.md), [workflows](docs/guides/WORKFLOWS.md), [voice](docs/guides/VOICE.md), [DO.IT and EMO](docs/guides/DESKTOP_ASSISTANT.md)
- [Privacy](docs/PRIVACY.md) and [Security policy](SECURITY.md)

## Agency Agents specialists

Ecosystem includes a curated catalog of 15 specialist roles from [msitarzewski/agency-agents](https://github.com/msitarzewski/agency-agents), pinned to commit [`dca2ec4`](https://github.com/msitarzewski/agency-agents/tree/dca2ec4dfad654e7e0b355786aa79566ecdeb7d1). The original MIT-licensed Markdown definitions and provenance manifest are shipped with the Python package; none of the upstream installers or automation scripts are executed. Ecosystem uses short, reviewed role guidance instead of injecting raw upstream Markdown into a live model.

- Discover: `jarvis-hub agency list`, `jarvis-hub agency search "security"`
- Inspect: `jarvis-hub agency show appsec-engineer` (add `--source` to view the original definition).
- Preview: `jarvis-hub agency prompt code-reviewer "Review this API design"`
- Local Ollama advice: `jarvis-hub agency ask backend-architect "Design a small REST API"`
- Dashboard: open `jarvis-hub dashboard`, select **Local chat** and choose a specialist for the current turn. To execute with a provider, launch the dashboard with `JARVIS_HUB_ALLOW_RUN=1`, choose **Execute task (approval)** in the conversation composer, select automatic routing or a provider and specialist, review the exact scope, then approve and run. The task result appears in the same conversation.
- OpenJarvis/MCP: `/agency list`, `/agency search research`, `/agency show research-synthesist`, `/agency prompt code-reviewer "Review this design"`. These slash commands cannot launch a provider.

Explicit foreground execution is available with the existing runner:

```bash
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub agency run code-reviewer "Review tests" --platform codex --cwd .
```

Use `--platform openjarvis`, `claude_code_fcc`, `freebuff` or `codex` according to the installed and configured provider. The command requires interactive confirmation, retains actual task status through the existing ledger, has a bounded timeout and optionally verifies an expected relative artifact using `--expect-artifact`. It does not auto-failover. A keyword heuristic blocks requests that look sensitive; this is not DLP. Providers may read or modify files according to their own permissions; role prompts are not a sandbox. Tool-free local advice relies on the trusted local Ollama daemon and model.

For a coordinated specialist team, preview a real serial workflow first:

```bash
jarvis-hub agency team software "Implement and test a feature" --platform codex --cwd . --artifact-dir .agency-evidence/demo
```

After reviewing the stages, add `--execute` and set `JARVIS_HUB_ALLOW_RUN=1`. Each stage requests separate approval, writes a fresh evidence report and passes only verified, bounded, sensitivity-screened evidence to its direct dependent. Use the `research` or `security` preset for other workflows. A missing/unchanged artifact, denied approval, failed runner or rejected handoff stops the workflow. Track progress in `jarvis-hub workflows list` or the dashboard. Use a fresh evidence directory each run.

This catalog is not 15 independently running models. Team execution uses real serial provider calls and is deliberately not autonomous. It does not change provider permissions, routing, approval, memory or desktop-control policies. See [integration details](docs/AGENCY_AGENTS.md).

## Current release: jarvis-hub

**One place to assign work.** Give a task to OpenJarvis (Jarvis) and `jarvis-hub` works out which platform should take it, explains the **pros and cons**, and launches it only when you say so.

**Release verification (20 December 2026):** 608 Python tests (4 skipped: two Node-client tests need Node on PATH and two browser tests need Playwright Chromium) and 11 Node adapter tests passed on the repository owner's Linux laptop. The native launcher, deterministic slash commands, policy-bound orchestration, artifact verification, preferences, MCP integration, Jarvis dashboard, computer-use broker, Agency Agents specialists and persistent memory are included. Experimental worktree scheduling and model-review execution remain outside the enabled release boundary. See [the 20 December audit and verification report](docs/engineering/AUDIT_2026-12-20.md) and [consolidation details](docs/engineering/SAFE_CONSOLIDATION_2026-12-19.md).

Platforms it knows about:

| Id | Platform | Typical job |
|---|---|---|
| `openjarvis` | [OpenJarvis](https://github.com/Gaushik2008/OpenJarvis) native agents | Quick questions, research, private data, scheduled work |
| `claude_code_fcc` | Claude Code through [Free Claude Code](https://github.com/Alishahryar1/free-claude-code) | Bug fixes, refactors, tests, git work |
| `freebuff` | [Freebuff](https://github.com/CodebuffAI/freebuff) | Free coding help, parallel agents |
| `desktop_assistant` | [DO.IT / DesktopAssistant](https://github.com/Gaushik2008/DesktopAssistant) | Open apps and sites, voice, music, timers |

This is a **separate, standalone repo**. It does not modify any of the four projects. It is pure Python standard library (no dependencies) and works in three ways:

1. **As a command line tool:** `jarvis-hub recommend "your task"`
2. **As an MCP server:** OpenJarvis and Freebuff load it as a tool provider, so you can ask Jarvis *"which platform should do this?"* in chat.
3. **As a local graphical dashboard:** `jarvis-hub dashboard` opens a browser interface through a private launch URL.

---

## Jarvis graphical dashboard and local API

```bash
jarvis-hub dashboard
```

Open the private URL shown in the terminal. The bundled dashboard and
versioned loopback API provide local Ollama chat, review-only plans, shared
conversation sessions with linked task IDs, structured one-time task approvals,
task submission/cancellation, task/workflow status, SSE progress, execution
logs, verified artifact retrieval, project registration/selection, model and
provider selection, health and diagnostics. Conversations support both provider
execution and a narrow, typed computer-request mode. The Computer workspace
exposes the installed managed terminal, filesystem, browser and desktop tools,
with individual scoped approvals, run status, cancellation, audit verification
and emergency stop. Automatic provider routing is deterministic and chooses
among detected foreground-capable providers, not verified live model accounts.
Each execution still needs explicit approval. The tool broker is not an OS
sandbox: terminal commands run with the operator's OS privileges; the managed
browser does not take over a personal Chrome profile. Every API call requires the
process bearer token; bindings are loopback-only with exact Host/Origin checks.
Providers are executed through the existing orchestration engine and task
ledger, never a duplicate runner. Existing CLI/MCP stays unchanged. Reinstall
the native launcher to also use `jarvis dashboard`; bare `jarvis` still starts
native terminal chat.

### Background work

On POSIX systems, start the existing queue supervisor in a terminal:

```bash
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub supervisor start
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub dashboard
```

In **Tasks & workflows**, request a background OpenJarvis task, set its queue
priority, and review whether to persist the approved prompt and directory for
queued-work recovery. Approve the exact scope, then queue the task. Supervised
work can continue after the dashboard closes. State and cancellation are
available through the shared task ledger; background model output is not
retained. Durable payloads are stored locally in unencrypted SQLite until
completion; do not submit secrets. This is a one-time background queue, not
calendar scheduling or unattended recurring automation.

### Live owner-machine acceptance

Installed or reachable does not mean authenticated or working. To exercise
the configured provider paths with a fresh, random response challenge:

```bash
jarvis-hub acceptance --local-chat --approve
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub acceptance --provider openjarvis --provider claude_code_fcc --provider codex --provider freebuff --approve --json
```

Run only the providers you intend to use; the command may consume quota. It
uses a fresh temporary working directory for each provider, never a registered
project, and reports whether the exact challenge was returned. It does not
include raw model output or credentials in its results. Native provider logs
may still exist outside Ecosystem. The directory is not
a sandbox and the installed provider retains its normal privileges. Exact
response matching is a connectivity/adapter smoke check, not independent proof
of model identity or general AI quality. Known unsupported paths remain
unverified rather than receiving a fabricated pass.

The Python and Electron main-process companion clients speak the same backend,
so the dashboard and DO.IT share conversation and task state. The actual DO.IT
avatar/voice IPC wiring, real desktop/browser environment and live provider inference are not verified in this slice.
![JARVIS Command Centre](docs/screenshots/hq-v11-home-1366.png)

The Command Centre can also plan and run **multi-step workflows** with per-step approvals
([guide](docs/guides/WORKFLOWS.md)), listen through **local speech recognition** and speak with a
shared voice (local Kokoro 82M `af_heart` by default, Piper and the browser voice as fallbacks, optional ElevenLabs: [voice](docs/guides/VOICE.md)), drive DO.IT's EMO robot ([DO.IT](docs/guides/DESKTOP_ASSISTANT.md)),
and search memory semantically ([benchmark](docs/engineering/MEMORY_BENCHMARK.md)).
Advanced local conversation adds adaptive endpointing, cancellable streaming speech,
label-only emotion cues, a persistent personality profile (`/v1/personality`) and
opt-in proactive suggestions (`/v1/hq/proactive`); modern voice benchmarks are in the
voice guide.
Status per requirement: [JARVIS_PROGRESS.md](docs/engineering/JARVIS_PROGRESS.md).

The **JARVIS Command Centre** (the landing page `/`, also at `/hq`) keeps projects,
hackathons, internships, planner tasks, the personal dashboard and the focus timer
in the local database, imports any older browser-only data once, updates every open
window live, and drives its animated core from real task events. See
[the API guide](docs/engineering/DASHBOARD_API.md#jarvis-command-centre-hq).
The **Memory** workspace stores explicitly saved facts, preferences and project
decisions across dashboard restarts. Search, edit or delete them any time, save a
sent message with **Save as memory**, and opt in
to relevant memory recall for a single local chat reply. Conversations remain
ephemeral; no chats are saved automatically. Memory is never automatically sent
to task providers, and other projects are excluded from recall. The SQLite
store uses private filesystem permissions by default; set `JARVIS_HUB_REQUIRE_ENCRYPTED_STORAGE=1`
to fail closed unless the state directory is on a mounted encrypted filesystem (see
[voice and storage guide](docs/guides/VOICE.md#encrypted-storage-policy-and-recovery) and
`jarvis-hub storage-check`). Do not store secrets. A full
scope (500 records) refuses new records instead of evicting old ones, and expired
records cannot be corrected. Replies render tables and code with copy actions. Read the
[API guide](docs/engineering/DASHBOARD_API.md) and [platform audit](docs/engineering/UNIFIED_PLATFORM_AUDIT.md).

---

## Delegate a task

Run `jarvis-hub delegate --cwd . "refactor the parser"` or ask Jarvis to use
`platform_delegate`. Both show the trade-offs and a proposed next step.
Use `delegate --json` or `plan --json` for automation. Delegation reports
`launch`, `in_process`, `handoff`, `local_only` or `unavailable`. A launch
proposal requires explicit approval. The plan includes the argument list
and working directory. It excludes environment values and SDK input.
Plans can contain task text, so treat them as private.

In Jarvis chat, OpenJarvis can handle a task directly. DO.IT receives a manual
hand-off. Freebuff automation requires Node, its SDK and a configured key.

For an external launch, approve the specific platform, task and directory.
The agent then calls `platform_run` with those values. This keeps the choice
fixed if availability changes between calls. The hub relies on the agent
to ask for approval. Leave launches disabled for untrusted clients.
See [the example agent instructions](config/jarvis-system-prompt.md.example).

---

## Table of contents

1. [Status: what is verified and what is not](#1-status-what-is-verified-and-what-is-not)
2. [How it fits together](#2-how-it-fits-together)
3. [Prerequisites](#3-prerequisites)
4. [Ports and URLs](#4-ports-and-urls)
5. [Step-by-step setup](#5-step-by-step-setup)
6. [Using it](#6-using-it)
7. [How the scoring works](#7-how-the-scoring-works)
8. [MCP tools reference](#8-mcp-tools-reference)
9. [Privacy and safety](#9-privacy-and-safety)
10. [Configuration reference](#10-configuration-reference)
11. [Troubleshooting](#11-troubleshooting)
12. [Known limitations](#12-known-limitations)
13. [Development](#13-development)
14. [Roadmap](#14-roadmap)
15. [Licenses](#15-licenses)

---

## 1. Status: what is verified and what is not

| Item | State |
|---|---|
| Task analysis, scoring, pros/cons report | **Tested** |
| Optional LLM task classifier | **Tested** against a fake OpenAI-compatible server (good, messy, hostile and failing replies, timeouts, remote-URL guard). Also tested through the installed OpenJarvis server backed by a local model fixture. Live models remain untested |
| MCP server handshake, tool list, tool calls | **Tested**, including against OpenJarvis's own client; read-only task and workflow status tools are covered by offline contract tests |
| Packaging (`pip install`, `jarvis-hub` command, runner file included) | **Tested** |
| Stack launcher (`up` / `status` / `down`) | **Tested** with stand-in services across separate processes. Also verified `jarvis serve` with a fixture model. Live FCC and DO.IT startup remain untested |
| `jarvis ask "<task>"` launch of OpenJarvis | Tested with the installed CLI and a fixture model. Live inference remains untested |
| Launcher overview | Live overview reads real local provider, task, workflow, approval, verification and Git state. FCC is shown as reachable only when the proxy and binaries respond; inference is not claimed |
| `fcc-claude -p "<task>"` launch of Claude Code | Verified argument forwarding with FCC 6.19.39 launch preparation and a synthetic configuration. Live inference remains untested |
| Freebuff launch through `@codebuff/sdk` | SDK 0.10.7 imported locally. Result handling tested offline. No live account run |
| Freebuff loading this MCP server from `.agents/mcp.json` | **Unverified.** Freebuff documents `mcp.json` there; the exact schema was not checked |
| Graphical dashboard and local API | Loopback API, conversation execution, scoped provider/computer approvals, task submission/cancellation, SSE, logs, artifacts and auth tested with deterministic providers and real temporary filesystem/terminal operations; owner laptop inference and desktop verification required |
| Independent AI review | A deterministic sandbox protocol fixture is available on supported Linux hosts. It always returns **inconclusive**; **no AI provider is enabled**, and review does not affect workflow completion; see [the review threat model](docs/engineering/REVIEW_SANDBOX.md) |
| FCC as OpenJarvis's model source | **Unverified**, optional (see [step 8](#step-8-optional-use-fcc-as-jarvis-model-source)) |
| DO.IT | Native execution remains a **manual hand-off**. Shared authenticated API and Python/Node companion clients are fixture-tested against the real loopback server; actual desktop IPC/voice wiring is pending |

Anything marked unverified is flagged again where you use it.

---

## 2. How it fits together

```
 You ── chat / voice ──► OpenJarvis (Jarvis)
                           │  loads jarvis-hub as an MCP tool provider
                           ▼
                    ┌─────────────────┐
                    │   jarvis-hub    │  analyse task → score platforms → pros/cons
                    └───┬─────────┬───┘
        read-only       │         │  launch (only with confirm + opt-in env)
    recommend / plan    │         ▼
                        │   ┌───────────────┬──────────────┬───────────────┐
                        │   │ jarvis ask    │ fcc-claude   │ node runner → │
                        │   │ (OpenJarvis)  │ -p (Claude   │ @codebuff/sdk │
                        │   │               │ Code via FCC)│ (Freebuff)    │
                        │   └───────────────┴──────────────┴───────────────┘
                        └─► DO.IT: hand-off text only ("say this to DO.IT")
```

Freebuff can load the same MCP server, so you can ask the hub for advice from inside Freebuff too.

---

## 3. Prerequisites

| Need | Why | Check |
|---|---|---|
| Python 3.10+ | Runs the hub | `python3 --version` |
| Git | Clone this repo | `git --version` |
| `pip`, or `uv` | Install the hub | `pip --version` / `uv --version` |
| Node.js (current LTS) | Only for the Freebuff SDK runner | `node -v` |
| OpenJarvis | The hub's host and one of the platforms | `jarvis --help` |
| FCC + Claude Code CLI | For the `claude_code_fcc` platform | `fcc-claude --help`, `claude --version` |
| Freebuff CLI or app | For the `freebuff` platform | `freebuff doctor` |
| DO.IT | Optional; hand-off only | |

OpenJarvis itself needs Python 3.11 to 3.13.

Optional keys: a `CODEBUFF_API_KEY` (<https://www.codebuff.com/api-keys>) only if you want the hub to launch Freebuff automatically.

---

## 4. Ports and URLs

| Service | URL |
|---|---|
| FCC proxy | `http://127.0.0.1:8082` |
| OpenJarvis server | `http://127.0.0.1:8000` (OpenAI-compatible at `/v1`) |

Write `127.0.0.1`, not `localhost`. DO.IT rejects hostnames on purpose.

---

## 5. Step-by-step setup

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
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install .
# or, for development:
pip install -e ".[dev]"
```

Check it:

```bash
jarvis-hub --version
jarvis-hub doctor
```

`doctor` prints `[ ok ]` / `[warn]` per tool. Warnings only mean something is not installed or running yet.

> The `jarvis-hub` command must be on the PATH of the process that starts OpenJarvis. With Option B, activate the venv in the same terminal before running `jarvis serve`.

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

This uses only supported OpenJarvis hooks and keeps a backup of `~/.openjarvis/config.toml`.
It writes `~/.openjarvis/ecosystem-mcp.json` and adds the Ecosystem MCP server to `[tools.mcp]`.
It enables the Ecosystem tools in `[tools]`, sets `[agent] default_agent = "native_react"`, and installs the
`$OPENJARVIS_HOME/agents/native_react/system_prompt.md` prompt override. It does not change OpenJarvis source files.

Install the launcher wrapper so typing `jarvis` prints the live overview and handles Ecosystem slash
commands without a model call. The real OpenJarvis executable is recorded and still runs all other
`jarvis` subcommands. Installation is idempotent and refuses to point the wrapper at itself:

```bash
jarvis-hub install-launcher
# If OpenJarvis is not on PATH yet, point to the real executable explicitly:
# jarvis-hub install-launcher --real-jarvis /path/to/OpenJarvis/.venv/bin/jarvis
```

The launcher adds only verbs OpenJarvis does not define. OpenJarvis's own `status`, `stop`,
`agents`, `memory`, `doctor` and `config` stay untouched; use `jarvis eco …` for the Ecosystem ones:

| Command | Runs |
| --- | --- |
| `jarvis` / `jarvis chat` | OpenJarvis chat with the Ecosystem overview and slash commands |
| `jarvis dashboard` | `jarvis-hub dashboard` (Command Centre at `/`, also `/hq`; assistant chat at `/assistant`) |
| `jarvis tasks …` | `jarvis-hub tasks …` |
| `jarvis models`, `jarvis logs` | `/models`, `/logs` Ecosystem commands |
| `jarvis eco <cmd> …` | any `jarvis-hub` command, e.g. `jarvis eco doctor`, `jarvis eco status` |

Re-run `jarvis-hub install-launcher` after upgrading to pick up new verbs.

Install-to-launch flow: install Ecosystem, run `install-openjarvis`, run `install-launcher`, set optional
providers, then type `jarvis`:

```bash
export JARVIS_HUB_ALLOW_RUN=1    # optional: allows approved launches
jarvis
```

The startup overview shows the active workspace and Git branch, provider readiness, selected model,
running/queued/completed/failed tasks, approvals, workflow and verification counts, recent activity
and available commands. `/status` and `/doctor` report live details. `fcc-claude` is labelled
`reachable (unverified)` until a real inference run confirms it; an old Node.js runtime marks
automated Freebuff as `degraded`.

#### Backup and uninstall

- Backups: `~/.openjarvis/config.toml.pre-ecosystem.bak` and, when an existing prompt override was
  replaced, `~/.openjarvis/agents/native_react/system_prompt.md.pre-ecosystem.bak`. Restore them with
  `cp` to undo the config and prompt changes.
- Launcher: the real OpenJarvis executable path is saved in `~/.openjarvis/ecosystem-launcher.json`.
  To remove the wrapper, delete `~/.local/bin/jarvis` and restore your original launcher or symlink
  with the path from that file.
- Package and data: run `pip uninstall jarvis-hub` or `uv tool uninstall jarvis-hub`. Remove
  `~/.openjarvis/ecosystem-mcp.json` and your private `~/.jarvis-hub` state directory if you no longer
  want tasks, workflow checkpoints, preferences or service records.

The existing OpenJarvis chat, model picker, `/model`, `/runtime`, `/history`, `/clear`, `/help` and all
`jarvis` subcommands stay in place. OpenJarvis loads sixteen Ecosystem tools: `platform_delegate`,
`platform_recommend`, `platform_plan`, `platform_run`, `hub_doctor`, `supervisor_status`, `task_status`,
`task_list`, `workflow_plan`, `workflow_list`, `workflow_status`, `ecosystem_command`, `service_status`,
`service_up`, `service_down`, and `execution_metrics`.

Ask in chat, for example:

```
Audit BriefReady and fix confirmed bugs.
```

OpenJarvis recommends a provider, shows the plan, asks for approval, then calls `platform_run` only after you agree.
Ecosystem slash commands are handled by the native prompt override through `ecosystem_command`:

```
/agents [use <id>|auto|info <id>]     /models [use <id>|auto]       /tasks [list|show <id>]
/workflows [list|show <id>]           /projects [add <path> [name]|use <name>|remove <name>]
/history (native OpenJarvis)          /review [<workflow-id>]       /status      /doctor
/settings [show|set provider|model|workspace <value>|reset]          /services [status]
/logs [<task-id>]
```

Read [the native integration guide](docs/engineering/OPENJARVIS_INTEGRATION.md) for the full flow, approval rules and verification results.
See `config/openjarvis-mcp.toml.example` for a manual snippet.

### Step 5: Connect it to Freebuff (optional)

```bash
jarvis-hub config freebuff
```

Save the JSON as `<your-project>/.agents/mcp.json` (example in `config/freebuff-mcp.json.example`). Freebuff reads `mcp.json` from there and starts stdio servers on the first prompt. The exact schema was not checked against Freebuff, so if it does not load, compare with <https://github.com/CodebuffAI/freebuff/blob/main/docs/agents-and-tools.md>.

### Step 6: Let the hub launch platforms (optional, off by default)

Launching starts a program that can edit files, so it is **off** until you opt in.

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

### Daily use: one command

```bash
jarvis              # start JARVIS + Command Centre in the browser + the EMO desktop app
jarvis stop         # stop what jarvis started
jarvis restart      # stop the owned services, then start them again
jarvis status       # show the live services and their health
jarvis doctor       # check installed tools, models, launcher and services
```

`jarvis` (installed by `jarvis-hub install-launcher`) can be run from any directory. It reuses
healthy services, recovers stale processes it owns, prints the private Command Centre link and
finds DesktopAssistant automatically (`--doit-dir`, `JARVIS_HUB_DOIT_DIR` or
`{"doit": {"cwd": "..."}}` in `~/.jarvis-hub/stack.json` still override discovery). If JARVIS is
killed, run `jarvis` or `jarvis restart` again: the desktop app reconnects by itself.
`jarvis-hub start` and `jarvis-hub stop` remain available for explicit stack control.

### Step 7: Start the whole stack with one command

```bash
jarvis-hub up --dry-run --doit-dir ~/path/to/DesktopAssistant
jarvis-hub up --doit-dir ~/path/to/DesktopAssistant
jarvis-hub status
jarvis-hub down
```

What `up` does, in order:

1. **FCC:** runs `fcc-server` and waits for `http://127.0.0.1:8082/health`. A 404 on this default URL triggers a legacy `/v1/models` check.
2. **OpenJarvis:** runs `jarvis serve --port 8000` and waits for `http://127.0.0.1:8000/health`.
3. **DO.IT:** runs `npm start` in the folder you gave (skipped if you give none). It is a desktop app with no health check, so it is only checked for staying alive for 3 seconds.

Rules it follows:

- **Already running means left alone.** A service that already answers is never restarted, and is not recorded, so `down` can never stop something `jarvis-hub` did not start.
- **`down` only stops what `up` started**, in reverse order, using the PIDs it saved in `~/.jarvis-hub/state.json`.
- On Linux the hub checks the boot ID, process start time and process group. Older live records without an identity require manual review. Stop the old stack before upgrading. If the state file is invalid, the hub leaves it untouched and reports its path.
- A timed-out start triggers cleanup. A live unresponsive service blocks duplicate starts. Concurrent start and stop operations share a lock. The DO.IT folder can come from `--doit-dir`, then `JARVIS_HUB_DOIT_DIR`, then `stack.json`.
- **Logs** go to `~/.jarvis-hub/logs/<service>.log`. A service that dies early is reported with the last lines of its log.
- **A server that answers with an error still counts as up**, with a warning. Example: OpenJarvis's `/health` returns 503 when its model engine is not reachable, so you will see `[HTTP 503: server is up but reports a problem...]` instead of a timeout.
- Pick services with `--only fcc,jarvis,doit`. Add `--allow-run` to start OpenJarvis with `JARVIS_HUB_ALLOW_RUN=1` (see [step 6](#step-6-let-the-hub-launch-platforms-optional-off-by-default)). `--wait 120` lengthens the per-service health wait.

**Windows and macOS:** FCC is normally a tray app, so `fcc-server` may not exist there. Open the FCC app yourself and run `jarvis-hub up --only jarvis,doit ...`. `up` will report `fcc-server not found` with this hint rather than hanging.

To change a command, health URL or folder, copy `config/stack.json.example` to `~/.jarvis-hub/stack.json` and edit it. Health URLs must use HTTP or HTTPS with `127.0.0.1`, `::1` or `localhost` and omit credentials, query and fragment. Health checks ignore proxies and redirects. Only configure trusted commands. Stack services inherit your shell environment.

Preview the resolved commands and folders with `jarvis-hub up --dry-run`.
Add `--json` for executable paths, health URLs, the launch setting and any
missing folders or programs. A preview runs offline and writes no state.
It returns 1 if local prerequisites are missing. It cannot tell whether a
service is already running. Use `status` for that check.

`doctor` reports invalid stack entries without printing their values.
`up` and `status` return 2 for malformed configuration instead of silently
substituting a different command or URL. Use `--only` to select a valid
service while repairing another entry. `down` uses saved state and remains
available. Relative executable paths such as `./launcher` resolve inside
the service's working directory. Keep keys out of command arguments because
the preview displays them.

For scripts, `doctor`, `up`, `status` and `down` support `--json`.
In `doctor --json`, service probe rows also include `service`, `elapsed_ms`,
`http_status`, `error_code` and `remediation`. An unreachable endpoint has
no HTTP status. An HTTP error means the service answered. A successful
probe confirms endpoint health only.
`jarvis-hub status --strict --json` exits with a failure when any selected
service is unavailable or its health endpoint returns a non-2xx status.
Check `ready` and `http_status` in each result. The default status exit code
still accepts an answering server even if it reports an error.

> **Verified:** the start, health wait, second-`up`, `status`, `down` and failure paths, using stand-in servers in separate processes. The installed `jarvis serve` also passed these lifecycle checks with a fixture model. Real FCC and DO.IT startup remain untested.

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
| 6 | Launch plan | `jarvis-hub plan --platform claude_code_fcc "say hello"` | Command shown, nothing run |
| 7 | Claude Code via FCC | `fcc-claude -p "say hello"` | A text reply |
| 8 | Freebuff | `freebuff doctor` | OK |
| 9 | Whole stack | `jarvis-hub up --doit-dir ...` then `jarvis-hub status` | Each service `[ ok ]` |

---

## 6. Using it

**Ask which platform to use** (read-only):

```bash
jarvis-hub recommend "research and compare note-taking apps"
```

**See the exact command for a platform** (runs nothing):

```bash
jarvis-hub plan --platform freebuff --cwd ~/my-project "add a dark mode toggle"
```

**Run it** (asks `Run this now? [y/N]`; add `--yes` to skip):

```bash
jarvis-hub run --platform claude_code_fcc --cwd ~/my-project "fix the failing login test"
```

**Typical routing:**

| Task | Expected winner | Why |
|---|---|---|
| "Refactor the payment module and add tests" | Claude Code via FCC | Strongest agent loop for multi-file code |
| "Open YouTube and play some music" | DO.IT | Desktop and voice actions |
| "Research and compare note-taking apps" | OpenJarvis | Research and memory, no cost, local |
| "Fix the bug in our confidential billing code" | OpenJarvis (hosted ones penalised) | Sensitive data should stay local |
| "Build me a small app, free" | Freebuff or Claude Code via FCC | Free coding agents |

Scores shift when a platform is not detected, so results on a machine with everything installed will differ from a bare machine.

---

### Run an ordered workflow

Pass each step as one quoted argument. Preview is the default and uses keyword
classification and local readiness probes. Review the platform, command and
directory for each step. This example uses a POSIX shell.

```bash
jarvis-hub workflow --json "compare parser libraries" "implement a parser" "review the parser"
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub workflow --execute "implement a parser" "review the parser"
```

Execution asks before each launch. Each of up to five steps has 120 seconds
of runner time. Steps share the working directory. Only successful completion
with nonempty output unlocks the next step. The hub never inserts a previous
answer into the next prompt. Review any file changes before approving the next
step. A refusal, interruption, failure, private step, unavailable agent or DO.IT
handoff stops the sequence. Earlier side effects remain. Check history before
running any step again. `jarvis-hub workflows cancel WORKFLOW_ID` marks the
workflow for cancellation and requests cancellation of its currently running
foreground task; the active runner acknowledges through the existing
cooperative cancellation path. The command does not kill an arbitrary PID.
Use `jarvis-hub workflows watch WORKFLOW_ID` to stream changed, redacted
checkpoint metadata as JSON Lines until the workflow reaches a terminal state.

By default the steps form an ordered chain. To run an explicit dependency graph,
declare edges with 1-based step numbers. This example runs inspection and
research in order, then implementation after both:

```bash
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub workflow --execute --depends-on 3=1,2 \
  "inspect the repository" "research implementation options" "implement the agreed change"
```

Custom declarations leave undeclared steps independent. Ready steps still run
one at a time because they share a workspace. Each launch retains its own
approval; failure stops the workflow. Resume requires the same step inputs and
dependency graph.

With `--json`, stdout contains a version 1 report with step numbers, dependencies,
actions, plans, statuses, task IDs and the 1-based scheduled IDs in
`execution_order`; steps remain listed in input order. Prompts for approval and
quoted runner results go to stderr. Reports can contain task text and paths.
Keep them private.
Keyword sensitivity detection can miss sensitive information.

### Execute an approved goal plan

For supported research and software goals, Ecosystem can generate its offline
step template and pass it to the same bounded workflow runner:

```bash
JARVIS_HUB_ALLOW_RUN=1 jarvis-hub goal execute --cwd ~/my-project \
  "Build a parser and add regression tests"
```

The generated graph is printed first. Each external step still shows its actual
provider launch plan and asks for separate confirmation. The original goal is
included in each generated step so the work remains specific. Workflow history
stores only its existing keyed approval binding and safe step metadata; it does
not persist the goal text or provider output. Private and manual desktop
handoff goals remain preview-only. Use `goal plan` to inspect without launching.

### Inspect previous runs

The foreground `run` command asks before it starts work and records a safe local
status. Inspect it with `jarvis-hub tasks list` or `jarvis-hub tasks show <id>`.
The ledger records state, platform, timestamps and exit status. It does not store
the prompt, working directory or output. After a process restart, approved or
running records are marked interrupted for review. They are never re-run
automatically. A live run holds an OS lock so another hub process inspecting
history does not misreport it as interrupted. This is history for foreground
runs, not a background worker.

### Teach the router your preferences

After trying a platform, rate its result explicitly.

```bash
jarvis-hub feedback record --platform freebuff --outcome helpful "write tests"
jarvis-hub feedback record --platform openjarvis --outcome unhelpful "refactor code"
jarvis-hub feedback show
jarvis-hub recommend --no-feedback "write tests"
jarvis-hub feedback clear --yes
```

The record command uses keywords offline. It saves counts by platform, capability
and outcome in `$JARVIS_HUB_HOME/feedback.json` (default `~/.jarvis-hub/feedback.json`).
It skips flagged sensitive tasks and stores no task text, paths or timestamps.
The command itself can remain in shell history. Use a generic description.

CLI and MCP rankings apply these preferences to matching tasks. Each capability
contributes its weight times the difference between helpful and unhelpful votes,
divided by the vote count plus two. The weighted average can change a score by
up to ten points. The reasons show any adjustment. Sensitive tasks and platforms
detected as unavailable receive no adjustment. Use `feedback show` to diagnose a
damaged file. Routing ignores invalid feedback and recording preserves the file.

## 7. How the scoring works

1. **Analyse the task.** Keyword rules (or the [optional LLM classifier](#smarter-task-analysis-optional)) produce needs: `coding`, `refactor`, `desktop`, `voice`, `research`, `long_running`, `quick_chat`, `tool_use`, plus `private` (secrets, confidential, keys, NDA) and `free`.
2. **Score each platform.** Each profile in `src/jarvis_hub/profiles.py` has 0 to 1 weights per capability. Fit is the weighted match, 0 to 100.
3. **Apply penalties.**
   - x0.6 if the platform is weak (0.2 or less) at something the task needs.
   - x0.5 if the task looks sensitive and the platform is hosted.
   - x0.7 if the platform is not detected on this machine.
4. **Render** the ranking with reasons, pros, cons, warnings and setup hints.

Detection uses `jarvis` on PATH, both `fcc-claude` and `claude` with a successful configured FCC health check, and either `freebuff` on PATH or its configured SDK runner. DO.IT is always "unknown" because it has no external signal.

### Smarter task analysis (optional)

Keyword rules distinguish “build a desktop app” from “open the app” and
“what is a desktop app?”. For an ambiguous request like “I need a tiny app
for tracking expenses”, an optional OpenAI-compatible classifier can use
more context.

```bash
export JARVIS_HUB_LLM_URL="http://127.0.0.1:8000/v1"    # your OpenJarvis server, or FCC: http://127.0.0.1:8082/v1
export JARVIS_HUB_LLM_MODEL="your-model-id"            # optional: defaults to the first model the endpoint lists
jarvis-hub recommend "build me a small app"
```

The report then says `Read by: llm (your-model-id)`. Force it with `--llm`, or ignore it with `--no-llm`. It works the same inside Jarvis chat because the MCP server inherits these variables from the shell that starts `jarvis serve`.

How it stays safe and reliable:

- **Any failure falls back to the keyword rules** (endpoint down, timeout, HTTP error, junk reply). The report says why: `Read by: keywords (fallback: ...)`.
- **The model's reply is only numbers.** It is parsed into 0 to 1 weights for a fixed list of capability names. Unknown names, booleans, strings and negatives are dropped, so it cannot add platforms or trigger anything.
- **The model can raise the sensitivity flag but never lower it.** A keyword hit such as "api key" or "confidential" always stays.
- **Keyword-sensitive tasks skip the classifier by default**, even on loopback because a local proxy may forward prompts. Only set `JARVIS_HUB_LLM_ALLOW_SENSITIVE=1` for a trusted endpoint. Keyword detection is imperfect. Use `--no-llm` to keep all classification local.
- The classifier rejects redirects, ignores proxy settings for loopback requests, and limits replies to 1 MiB. Put credentials in `JARVIS_HUB_LLM_KEY`. Base URLs must omit user info, query and fragment.
- **Your task text goes to that endpoint.** If it is FCC, it reaches whichever provider FCC routes to. Use the OpenJarvis endpoint with a local model for private work. A non-loopback URL is refused unless `JARVIS_HUB_LLM_ALLOW_REMOTE=1`.
- Task text is cut to 2,000 characters; the call times out after 8 seconds (`JARVIS_HUB_LLM_TIMEOUT`, 1 to 60).

> Tested with a model fixture both directly and through OpenJarvis. OpenJarvis's `/v1/chat/completions` returns 503 when its own model engine is unreachable, which the hub treats as a failure and falls back from. Small local models may return malformed JSON more often; that also falls back.

**The weights are my judgment, not benchmarks.** Tune them with a JSON file (`config/overrides.json.example`):

```bash
export JARVIS_HUB_OVERRIDES="$HOME/.config/jarvis-hub/overrides.json"
```

```json
{ "freebuff": { "caps": { "private": 0.4 } } }
```

Unknown platform ids and capability names are ignored; a malformed file is ignored.

---

## 8. MCP tools reference

| Tool | Arguments | Effect |
|---|---|---|
| `platform_delegate` | `task`, `cwd?`, `no_llm?` | Propose a hand-off. Read-only. |
| `platform_recommend` | `task`, `no_llm?` | Ranked comparison with pros, cons, warnings. Read-only. |
| `platform_plan` | `platform`, `task`, `cwd?` | Shows the exact command and notes. Runs nothing. |
| `platform_run` | `platform`, `task`, `cwd?`, `confirm` | Launches it. Needs `confirm: true` **and** `JARVIS_HUB_ALLOW_RUN=1`. |
| `hub_doctor` | none | Same checks as `jarvis-hub doctor`. Read-only. |
| `supervisor_status` | none | Local background supervisor health and queue counts. Read-only. |
| `task_status` | `id` | Safe metadata for one background task. Read-only. |
| `task_list` | none | Safe foreground and background task history. Read-only; stale foreground ownership is reported without rewriting the ledger. |
| `workflow_plan` | `goal` | Offline dependency preview. Never executes. |
| `workflow_list` | none | Authenticated local workflow checkpoint metadata. Read-only. |
| `workflow_status` | `id` | One workflow's checkpoint metadata. Read-only; abandoned active state is reported in the response without rewriting history. |
| `ecosystem_command` | `command` | Run an Ecosystem slash command against live backends (`/agents`, `/models`, `/tasks`, `/workflows`, `/projects`, `/history`, `/review`, `/status`, `/doctor`, `/settings`, `/services`, `/logs`). Service start/stop only returns an approval prompt. |
| `service_status` | none | Configured local service health. Read-only. |
| `service_up` | `only?`, `wait?`, `confirm` | Start services. Needs `confirm: true` **and** `JARVIS_HUB_ALLOW_RUN=1`; ask the user first. |
| `service_down` | `only?`, `confirm` | Stop only services started by jarvis-hub. Needs `confirm: true` **and** `JARVIS_HUB_ALLOW_RUN=1`; ask the user first. |

The plan and delegation tools return both text and `structuredContent`.
Clients identifying themselves as OpenJarvis or Freebuff can receive an
in-process decision for their own work. Client names have no effect on
launch permissions. Pass `no_llm: true` for offline keyword analysis, or
use the CLI option `--no-llm` with `recommend` or `delegate`.

Transport: newline-delimited JSON-RPC 2.0 over stdio. It echoes the protocol version the client requests and never replies to notifications.

---

## 9. Privacy and safety

Where your data goes:

| Platform | Data destination |
|---|---|
| OpenJarvis with a local model | Stays on your machine |
| OpenJarvis via FCC | The provider you picked in FCC |
| Claude Code via FCC | The provider FCC routes to |
| Freebuff | Freebuff's servers (hosted, ad-funded) |
| DO.IT | Commands local; chat and voice go to its configured backend |

What the hub does to stay safe:

- Only `platform_run` can launch an agent over MCP. The CLI can also run tasks, manage stack services and update feedback.
- Launching needs explicit confirmation, plus an environment opt-in for the MCP path.
- Commands are **argv lists, never shell strings**, so characters like `;` or `$(...)` in a task are inert.
- The child process gets a **minimal environment** (PATH, HOME and similar) plus only `CODEBUFF_API_KEY` for Freebuff.
- The working directory must exist. The runner drains stdout and stderr while retaining up to 100,000 and 2,000 characters respectively. On timeout (600 seconds by default), the hub stops the POSIX process group or the direct Windows child. Detached descendants may continue.
- `doctor` never prints secret values.

Your own rules of thumb: keep secrets, client data and NDA material on the local path; do not commit `.env` or config files with keys; bind servers to `127.0.0.1`.

The hub cannot tell whether a task is truly sensitive. It only reacts to keywords.

---

## 10. Configuration reference

| Setting | Where | Meaning |
|---|---|---|
| `JARVIS_HUB_OVERRIDES` | environment | Path to a JSON file of profile overrides |
| `JARVIS_HUB_ALLOW_RUN` | environment, set where `jarvis serve` starts | `1` allows `platform_run` over MCP |
| `JARVIS_HUB_LLM_URL` | environment | OpenAI-compatible base URL (with `/v1`) that turns on the LLM classifier |
| `JARVIS_HUB_LLM_MODEL` | environment | Model id for the classifier (default: first model listed) |
| `JARVIS_HUB_LLM_KEY` | environment | Bearer token for the endpoint, if it needs one |
| `JARVIS_HUB_LLM_TIMEOUT` | environment | Seconds to wait, default 8 |
| `JARVIS_HUB_LLM_ALLOW_REMOTE` | environment | `1` allows a non-loopback classifier URL |
| `JARVIS_HUB_LLM_ALLOW_SENSITIVE` | environment | `1` permits classification of tasks flagged as sensitive |
| `CODEBUFF_API_KEY` | environment | Used only for the Freebuff SDK runner |
| `JARVIS_HUB_HOME` | environment | Folder for state and logs (default `~/.jarvis-hub`) |
| `JARVIS_HUB_DOIT_DIR` | environment | DesktopAssistant folder, so `up` can start DO.IT without `--doit-dir` |
| `~/.jarvis-hub/stack.json` | file | Per-service overrides for `up` (see `config/stack.json.example`) |

CLI: `jarvis-hub recommend|feedback|delegate|plan|run|up|status|down|doctor|mcp|config`, plus `--version`. Use `jarvis-hub <command> --help` for flags.

Example files in `config/`:

- `openjarvis-mcp.toml.example`
- `freebuff-mcp.json.example`
- `overrides.json.example`
- `openjarvis-engine-fcc.toml.example`
- `stack.json.example`

---

## 11. Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `jarvis-hub: command not found` | Not on PATH | Activate the venv, or use `uv tool install --editable .`, then open a new terminal |
| OpenJarvis shows no `platform_*` tools | MCP not enabled or hub not on PATH for that process | Check `[tools.mcp]`, run `which jarvis-hub` in the same shell as `jarvis serve`, restart it |
| Jarvis does not call the tool | Model chose not to | Say "use the platform_recommend tool for: ..." |
| `platform_run` says Refused: confirm | `confirm` not true | The model must ask you, then pass `confirm: true` |
| `platform_run` says Refused: JARVIS_HUB_ALLOW_RUN | Opt-in missing | `export JARVIS_HUB_ALLOW_RUN=1` before `jarvis serve` |
| Router shows FCC "not detected" | `fcc-claude` missing or FCC not running | Start FCC; open a new terminal |
| `fcc-claude -p` opens an interactive session or errors | FCC does not forward `-p` | Run `fcc-claude` interactively; open an issue and the launch command can change |
| Freebuff runner exits with code 2 | `CODEBUFF_API_KEY` not set | Export it in the shell that runs the hub |
| Runner says cannot find `@codebuff/sdk` | Deps not installed | `cd src/jarvis_hub/runners/freebuff && npm ci --ignore-scripts` |
| `not found on PATH` on launch | Binary missing in that shell | Start the hub from a shell where the tool works |
| DO.IT says backend unreachable | Used `localhost` | Use `http://127.0.0.1:8000/v1` |
| `up` says `fcc-server not found` | FCC is a tray app on your OS, or not installed | Open the FCC app, then `jarvis-hub up --only jarvis,doit ...` |
| `up` shows `HTTP 503` for jarvis | OpenJarvis is running but its model engine is unreachable | Start FCC or your Ollama, check `[engine]` in `config.toml`, then `jarvis-hub status` |
| `up` times out for a service | It is slow to start or crashed | Read the log path printed in the message; raise `--wait` |
| `down` says nothing is running | Those services were already running before `up` (never stopped by design) or were started elsewhere | Stop them where you started them |
| DO.IT will not start from `up` | Folder wrong or `npm install` not run | Check `--doit-dir`, run `npm install` there |
| `Read by: keywords (fallback: ...)` although `JARVIS_HUB_LLM_URL` is set | The reason is printed after `fallback:` | `endpoint not reachable`: start OpenJarvis or FCC. `HTTP 503`: its model engine is down. `no JSON`/`no usable`: the model ignored the format; try a larger model |
| `...not a loopback address...` | URL points off this machine | Use a `127.0.0.1` URL, or set `JARVIS_HUB_LLM_ALLOW_REMOTE=1` knowingly |
| Freebuff ignores `.agents/mcp.json` | Schema or trust prompt | See Freebuff's `docs/agents-and-tools.md`; its repo trust flow may withhold `mcp.json` until you approve |

---

### Explicit NVIDIA NIM cloud chat

The standalone adapter uses NVIDIA's hosted chat-completions endpoint. It is
**not** an automatic routing fallback, coding tool runner, or multi-agent backend.
To configure it, set `NVIDIA_API_KEY` in your environment using your preferred
secret-management method and choose an available model ID from the NVIDIA catalog
(`JARVIS_HUB_NIM_MODEL`). Never commit API keys.

```bash
export JARVIS_HUB_NIM_MODEL='your-provider/model-id'
jarvis-hub nim status
jarvis-hub nim chat "Explain a binary search" --approve
jarvis-hub nim acceptance --approve --json
```

- `status` is an offline configuration check, not proof of live inference.
- `--approve` authorizes one network request and possible provider charges.
  Only the supplied text is sent, without memory, workspace files or tools.
  Use `--stdin` instead of a prompt argument to avoid putting prompt text in shell history.
- Obvious sensitive input is refused; detection is heuristic, so do not send
  private information. HTTP redirects are rejected and failures are not retried.
- The adapter limits prompt length, response size, output tokens and socket
  timeout. This is a completed-response CLI, not token-by-token streaming or a
  hard real-time deadline. A truncated or tool-call response is not success.
- Local HTTP fixture tests do not establish model availability or live account access.

### Offline behavioral evaluation

Run `jarvis-hub evaluate` for per-category counts, or use `--json` to inspect each
scenario. The 1,000 synthetic probes use real policy and planning assertions rather
than unconditional success, without writing to the user memory database. They do
not measure live model accuracy, microphone quality or agent task completion.

## 12. Known limitations

- **Multi-agent collaboration helper:** `multi-agent run` executes real specialist stages through the existing workflow engine (approvals, checkpoints, dependency-aware artifact handoffs, deterministic artifact verification, bounded retries and `--step-timeout 1-600`). It needs `--execute`, `JARVIS_HUB_ALLOW_RUN=1` and a fresh relative `--artifact-dir`. The legacy `execute_collaboration(..., launch=...)` callback remains for tests; without `execute=True` it returns `unsupported` and runs nothing.
- **MCP configuration mutations:** `/settings set|reset`, `/projects add|use|remove`, `/agents use|auto`, `/models use|auto` and `/memory save|delete` called through `ecosystem_command` require both `confirm: true` and `JARVIS_HUB_ALLOW_RUN=1`. This is a gate, not a human approval channel; keep the MCP server disabled for untrusted clients.
- **Live inference:** Ollama, OpenJarvis (local Ollama model) and Codex live acceptance checks passed on the owner laptop. A real four-specialist Codex workflow produced verified artifacts and passing tests. OpenJarvis stage execution exceeded 300s on the local model and failed honestly at its bound. FCC/Claude Code was blocked by upstream HTTP 529 and a model-mapping error; Freebuff needs `CODEBUFF_API_KEY`; NVIDIA NIM standalone chat is implemented and fixture-tested, but live inference remains unverified; Nebius Token Factory is implemented with consent gating and fixture-tested, but no live Nebius key was available in this environment; Codex uses `--sandbox workspace-write --skip-git-repo-check --ignore-user-config` and its own sign-in.
- **Multi-agent cancellation and long stages:** cancellation, timeouts and failure propagation are implemented and tested; choose `--step-timeout` up to 600s for slow local providers.
- **Native chat streaming:** OpenJarvis chat prints a completed tool observation and final answer. Token-by-token streaming is not added; `platform_run` returns the real bounded provider output after completion.
- **Keyword analysis** can misroute oddly phrased tasks. Treat the ranking as a second opinion.
- **Scores are heuristics**, not measurements.
- **DO.IT desktop companion:** the DesktopAssistant branch `doit-ecosystem-integration-202612` now connects through the authenticated loopback dashboard with shared sessions, approvals, cancel, offline fallback and session recovery. A real Electron acceptance run passed. Voice uses the existing desktop speech stack; live microphone recognition was not exercised in the acceptance run. The branch is not merged into DO.IT main yet.
- **Freebuff CLI has no headless mode**; automation needs its SDK and an API key.
- **Free tiers change.** FCC's providers and Freebuff's terms and regions can change at any time.
- **FCC is an independent project**, not affiliated with or endorsed by Anthropic.
- Approved parallel workflows can share only verified, small text artifacts with direct dependent steps. Transfer limits and its prompt-injection boundary are documented in [ARTIFACTS.md](docs/engineering/ARTIFACTS.md).

---

## 13. Development

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
node --test tests/freebuff.test.mjs tests/doit.test.mjs   # optional offline bridge and companion tests with Node 18+
```

### Installation and integration checks

Build the wheel, then install it into a disposable environment for smoke tests.

```bash
python -m pip wheel . --no-deps --wheel-dir dist
python scripts/check_install.py dist/jarvis_hub-0.3.0-py3-none-any.whl
python -m pytest -q
node --test tests/freebuff.test.mjs
```

For the optional OpenJarvis check, use an OpenJarvis checkout with its Python
environment installed. The example assumes sibling repositories and a hub
virtual environment at `.venv`. It runs on Linux with two free loopback ports.

```bash
PATH="$PWD/.venv/bin:$PWD/../OpenJarvis/.venv/bin:$PATH" \
  ../OpenJarvis/.venv/bin/python scripts/verify_openjarvis.py
```

The script starts a deterministic model fixture and an isolated OpenJarvis
server. It checks MCP discovery, delegation, `jarvis ask`, repeated startup,
classification and shutdown. It needs no model download, key or paid service.
For phase results see [the development log](DEVELOPMENT_STATUS.md) and [engineering worklog](docs/engineering/WORKLOG.md). CI runs Python 3.10 through 3.12, packaging checks and the offline Node adapter suite.

Layout:

```
src/jarvis_hub/
  profiles.py     platform profiles: capabilities, pros, cons, overrides
  router.py       task analysis, availability probes, scoring, rendering
  classifier.py   optional LLM task classifier with keyword fallback
  feedback.py     aggregate ratings and bounded score changes
  storage.py      atomic local state and file locking
  delegate.py     read-only hand-off selection
  dispatch.py     launch plans and the subprocess runner
  mcp_server.py   stdio MCP server (stdlib only)
  stack.py        up / status / down for FCC, OpenJarvis and DO.IT
  doctor.py       environment checks
  preferences.py  private provider, model, project and workspace settings
  ecosystem.py    live backend for native slash commands and MCP
  openjarvis_integration.py  supported OpenJarvis config and prompt installer
  cli.py          jarvis-hub command
  runners/freebuff/   Node bridge to @codebuff/sdk
config/           example config files
tests/            router, dispatch and MCP tests
```

To add a platform: add a profile in `profiles.py`, a probe in `router.default_probes`, and a branch in `dispatch.build_plan`.

---

## 14. Roadmap

1. Verify and, if needed, fix the `fcc-claude` and Freebuff launches on a real machine.
2. Give DO.IT a small loopback-only inbound endpoint so Jarvis can drive it.
3. ~~LLM task classifier~~ Done (optional). Next: verify it against a real endpoint and tune the prompt for small local models.
4. ~~Record platform choices and nudge the weights.~~ Done via explicit local feedback.
5. ~~One launcher script~~ Done: `jarvis-hub up`. Next: verify it against the real services.

---

## 15. Licenses

This repo: **MIT**.

| Project | License |
|---|---|
| OpenJarvis | Apache-2.0 |
| Free Claude Code | AGPL-3.0 |
| DesktopAssistant | MIT |
| Freebuff | Apache-2.0 |
| NVIDIA NOCA | Apache-2.0 (design ideas only; no code included, see [the audit](docs/NOCA_INTEGRATION.md)) |

jarvis-hub runs FCC only as a **separate local process** and contains none of its code, so AGPL obligations do not attach to this repo. Keep it that way: do not copy FCC code in.

For an optional no-provider FCC integration check on Linux, add the Ecosystem
and FCC launchers to PATH and run `python scripts/verify_fcc.py`. It uses a
temporary home, selects a free loopback port and runs only the Claude version
command. No task is sent to a model. FCC account configuration is isolated.

### Run approved work in the background (POSIX)

The local supervisor supports bounded OpenJarvis jobs. Starting it and
submitting a task both require `JARVIS_HUB_ALLOW_RUN=1`; each task also requires
`--approve`. By default, prompts and directories stay in memory, so queued
ephemeral work is blocked after restart. Opt into durable recovery for work
that has not started with `--persist-payload`:

```bash
export JARVIS_HUB_ALLOW_RUN=1
jarvis-hub supervisor start --workers 2
jarvis-hub tasks submit --platform openjarvis --approve "inspect the parser"
jarvis-hub tasks submit --platform openjarvis --approve --persist-payload \
  --priority 7 "inspect the parser after restart"
jarvis-hub tasks list --json
jarvis-hub tasks show TASK_ID --json
jarvis-hub tasks cancel TASK_ID
jarvis-hub supervisor status --json
jarvis-hub supervisor stop
```

`--persist-payload` stores the approved prompt and working directory in a
private local file while queued or running. It is removed when the task becomes
terminal. A queued task with a valid saved payload can resume after supervisor
restart; running tasks become interrupted and are never replayed. Inspect task
history before retrying uncertain work. Provider output is not persisted.
Priority ranges from 0 (normal) to 9 (highest); tasks at equal priority run in
submission order. Existing history version 1 is migrated to version 2 with
priority 0 for older tasks. Durable payload version 1 is likewise migrated to
version 2; new records use the explicit priority field.
Background execution is POSIX-only and currently supports OpenJarvis.

### SQLite migration and recovery

Execution metadata lives in `ecosystem.db` under `JARVIS_HUB_HOME` (default
`~/.jarvis-hub`). Keep the directory private. Stop older writers before upgrading.
Workflow inspection includes authenticated legacy history before import. The first
workflow mutation imports that history and its marker atomically. Original JSON
files are retained, including any legacy durable prompts. Protect those backups.
If validation fails, stop writers and preserve the directory including SQLite
sidecars and workflow key for inspection. Review external effects before retrying
interrupted work. Removing a database row does not guarantee physical erasure.

## Provider contracts and workflow approval

See [provider capabilities](docs/engineering/PROVIDERS.md) for readiness signals
and structured failure codes. To pre-authorize a serial OpenJarvis workflow,
review the [policy guide](docs/engineering/POLICY.md) and
[example](config/workflow-policy.json.example). Approval remains interactive by
default. DO.IT remains a manual handoff.

### Execution metrics

Run `jarvis-hub metrics --json` or call the MCP tool `execution_metrics`
with an empty object. The [aggregate report](docs/engineering/METRICS.md)
counts retained task and workflow states, provider outcomes, and available
timing samples. It does not inspect live processes or trigger recovery.

### Parallel workflows on POSIX

Since 2026-12-25 agent programs start one at a time ([one inference at a time](docs/guides/INFERENCE.md));
a parallel policy still orders steps by dependency.

[Version 2 policy](docs/engineering/POLICY.md#version-2-on-posix) schedules
independent OpenJarvis steps in explicitly reviewed working directories.
[Workspace locks](docs/engineering/WORKSPACE_LOCKS.md) protect cooperating
launches that share a state directory. They cannot confine writes to a folder.
Use isolated projects and check for surviving processes after a crash.

### Optional Omega backend (experimental, explicit foreground only)

Ecosystem can delegate a task to a locally installed [Omega](https://github.com/future-agi/omega)
agent spec without replacing OpenJarvis or the other providers. See
[the Omega integration guide](docs/engineering/OMEGA_INTEGRATION.md) for requirements,
the approval flow, and current limits. Omega is not automatically recommended or started.
