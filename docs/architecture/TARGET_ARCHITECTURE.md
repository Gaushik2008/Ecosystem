# Ecosystem target architecture

Ecosystem is a **local-first agentic AI operating layer** that runs on the
user's existing operating system. It is not an operating-system replacement, a
Linux distribution or a bootable image. The target is one assistant layer shared
by DO.IT, the Jarvis dashboard, native OpenJarvis chat/CLI and MCP clients, with
one policy, memory and verification spine.

This is the intended architecture, not a claim that every component exists on
`main`. Current evidence is in [CURRENT_STATE.md](CURRENT_STATE.md); gaps and
sequencing are in [GAP_ANALYSIS.md](GAP_ANALYSIS.md) and
[IMPLEMENTATION_ROADMAP.md](IMPLEMENTATION_ROADMAP.md).

## 1. Product principles

1. **Local first, explicit remote.** Private data stays local by default.
   Hosted providers, cloud models or remote services require an explicit user
   choice or trusted configuration; no silent transmission.
2. **Understand -> plan -> authorize -> route -> execute -> verify -> report.**
   Planning and previews never grant execution authority. A model cannot
   approve its own consequential action.
3. **Permission-scoped computer use.** Access to terminal, browser, desktop
   applications, screen, keyboard/mouse and files is granted per task/session
   with explicit scopes. Destructive, privileged, external-disclosure and
   production actions need separate confirmation.
4. **Honest provider states.** Track installed, configured, reachable,
   authenticated, inference-verified, degraded and unavailable separately.
   Health checks do not prove inference.
5. **Fail closed, no fabricated results.** Errors, unavailable providers,
   missing verification and uncertain side effects are reported as such. No
   automatic replay of started work.
6. **One orchestration and evidence spine.** Every client uses the same
   approval, task, workflow, artifact, memory and audit contracts.
7. **Standard library first, optional local tools.** Keep the Python core
   portable; add optional Node/Electron/browser components behind explicit
   contracts and bounded dependencies.
8. **Preserve working behavior.** Extend existing OpenJarvis integration and
   existing execution/policy modules; do not rewrite them or create a second
   terminal/dashboard stack with incompatible safety rules.

## 2. Target logical architecture

```mermaid
flowchart TD
  U[User]

  subgraph Clients[Clients]
    DOIT[DO.IT desktop companion<br/>voice + typed instructions]
    DASH[Jarvis dashboard<br/>browser / Electron]
    OJ[Native OpenJarvis chat + CLI]
    MCPC[MCP clients]
  end

  U --> DOIT
  U --> DASH
  U --> OJ
  U --> MCPC

  subgraph Control[Shared control plane]
    API[Authenticated literal-loopback API<br/>versioned sessions, events, approvals]
    ORCH[Orchestrator<br/>planning, routing, policy, approvals]
    EVT[Event + audit stream]
    MEM[Shared memory service]
    RES[Research + citation service]
  end

  DOIT --> API
  DASH --> API
  OJ --> API
  MCPC --> API
  API --> ORCH
  API --> EVT
  ORCH --> MEM
  ORCH --> RES

  subgraph Exec[Execution runtime]
    RUN[Foreground bounded runner]
    QUEUE[Durable queue + scheduler/triggers]
    POLICY[Permission + approval engine]
    WORK[Workspace/process/sandbox manager]
    COMP[Computer-use capability broker]
    PROV[Provider adapters]
  end

  ORCH --> POLICY
  POLICY --> RUN
  POLICY --> QUEUE
  RUN --> WORK
  QUEUE --> WORK
  WORK --> PROV
  WORK --> COMP
  COMP --> OS[Existing OS: terminal, files, Chrome, apps, screen, keyboard]
  PROV --> PROVS[OpenJarvis / Ollama / FCC / Freebuff /<br/>Omega / Codex / Antigravity adapters]

  subgraph Evidence[Verification and evidence]
    VER[Deterministic verification<br/>files, tests, diffs, builds]
    REV[Sandboxed independent review]
    CIT[Citation + source verification]
    AUD[Audit ledger + metrics]
  end

  PROV --> VER
  COMP --> VER
  VER --> REV
  RES --> CIT
  VER --> AUD
  CIT --> AUD
  EVT --> AUD

  subgraph Store[Local storage]
    DB[(SQLite execution store)]
    ART[(Verified artifacts/evidence)]
    MSTOR[(Scoped persistent memory)]
    STATE[Private settings + keys via OS/env]
  end

  ORCH --> DB
  RUN --> DB
  QUEUE --> DB
  VER --> ART
  MEM --> MSTOR
  AUD --> ART
  API --> STATE
```

### Trust boundaries

- **Clients are untrusted to authorize actions.** DO.IT, dashboard, MCP clients
  and models can request work, but the approval engine decides whether a
  consequential action is authorized. Native UI and CLI provide the human
  confirmation surface.
- **Providers are untrusted for policy and permissions.** Provider output is
  data. It cannot change scopes, supply argv, approve work or mark verification
  passed.
- **The OS is not a sandbox.** Normal coding providers run with the user's OS
  permissions. Computer-use and untrusted review need explicit permission
  scopes, audit and, where required, OS/container isolation.
- **Local loopback is still a network boundary.** Every local API requires
  authentication, exact loopback bind, strict Host/Origin checks, no CORS, CSP,
  bounded bodies and no request/token logging.

## 3. Core components and contracts

### 3.1 Shared companion/control API

Extend the PR #39 foundation (authenticated literal-loopback HTTP API v1)
rather than inventing a second API:

- **Transport:** `127.0.0.1` only (literal IPv4; optional `::1` with tested
  host checks), random bearer token held in memory/private client storage,
  strict Host/Origin, no CORS, CSP, `no-store`, bounded request/response and
  connection limits.
- **Versioning:** `/v1/...` resource API with explicit JSON schemas. Keep
  read-only metadata endpoints separate from mutation and approval endpoints.
- **Sessions:** bounded ephemeral and explicit durable sessions. Conversation
  transcripts are opt-in durable; secrets and system tokens are never logged.
- **Events:** server-sent or bounded polling event stream for task, workflow,
  approval, verification, provider and computer-use state changes. Clients
  reconnect idempotently; no automatic task replay.
- **Approval contract:** approvals are created by the engine, shown to the
  human in a native client/CLI, and resolved with an unforgeable approval id
  bound to target, parameters, directory, provider and expiry. Models and
  `/commands` cannot approve directly. A client receives only the scopes and
  actions the user granted.
- **Client identities:** DO.IT, Jarvis dashboard, OpenJarvis and CLI get
  separate scoped tokens/identities. Token scope limits metadata and actions;
  identity never grants launch permission.
- **No raw command/arbitrary execute endpoint.** Execution goes through typed
  orchestration and capability tools with policy.

### 3.2 Orchestrator

The orchestrator owns intent to authorized plan:

1. **Task intake:** normalize task, workspace, client, privacy and budget.
2. **Analysis:** keyword + optional guarded LLM classification; conservative
   sensitivity flag that a model can raise but never lower.
3. **Planning:** deterministic templates plus optional review-only assisted
   planning; explicit goal DAGs with dependencies.
4. **Routing:** capability profiles, local feedback, retained outcomes,
   provider consent and live readiness. Auto-routing never picks a hosted
   provider for sensitive tasks.
5. **Policy binding:** build an immutable scope containing steps, providers,
   directories, executable identities, model ids, environment policy, artifact
   expectations, review policy and time/call budgets. Any change requires a new
   approval.
6. **Execution dispatch:** foreground, queued, scheduled or autonomous plan
   passed to the execution runtime; results and evidence returned to the
   requesting client.

Model/provider selection must support: automatic, preferred provider, explicit
provider, explicit model and per-task override. Selected OpenJarvis models must
not break policy workflows (fix the current v1/v2 argv mismatch).

### 3.3 Provider platform

Each provider adapter declares reviewed capabilities and a readiness state
machine:

| State | Meaning | Evidence source |
| --- | --- | --- |
| `installed` | executable/SDK/binary present | bounded filesystem/PATH probe |
| `configured` | required settings/model/spec present and valid | validated config/schema check |
| `reachable` | local daemon or endpoint answers | loopback health/API probe |
| `authenticated` | credentials accepted by provider | non-inference account/status check or verified result |
| `inference_verified` | a real minimal inference succeeded recently | recorded verification event with provider, model, time, bounded digest |
| `degraded` | usable only partly, e.g. old Node, missing optional feature | diagnostics + fault reason |
| `unavailable` | cannot execute or explicitly disabled | reason code |

Rules:

- Readiness is not permission. Routing uses readiness only as a suitability
  signal; execution still requires approval.
- Claims cap at the strongest state proven. Proxy health is `reachable`, not
  `inference_verified`.
- Record inference verification as a separate event with timestamp and expiry;
  never fabricate it from exit code alone or cache it across changed provider
  config/models/binaries.
- Provider matrix target:
  - **OpenJarvis + Ollama:** local default, background/scheduled foundation;
    preserve existing native identity and CLI.
  - **FCC / Claude Code:** foreground coding adapter after live `fcc-claude -p`
    verification, model-id validation and Node compatibility checks.
  - **Freebuff:** CLI interactive distinction; SDK automation requires Node >=
    18, pinned `@codebuff/sdk`, API key and live smoke.
  - **Omega (PR #38):** explicit-only foreground adapter first; then optional
    policy-bound workflows and background only after spec/run-store/cancel
    contracts are verified.
  - **OpenJarvis NIM/Ollama models:** model selection must stay validated;
    explicit remote model choice and privacy labeling required before UI use.
  - **Codex, Antigravity, Claude web/other assistants:** add only with a
    documented, reviewed execution/cancellation/data-handling contract; no
    blind automation or scraping.
- No credentials in argv, plans, logs, UI URLs or repository files. Use OS
  keychain/env and pass only the minimum needed to a child process.

### 3.4 Execution runtime

- **Foreground runner:** argv list, working directory, minimal environment,
  bounded stdout/stderr, timeout, cooperative cancellation, process-tree
  cleanup, optional OS sandbox profile and artifact verification. Existing
  `dispatch.py` is the reference implementation.
- **Durable queue and scheduler:** extend the existing POSIX supervisor beyond
  OpenJarvis-only, with provider-specific worker validation. Add persisted
  schedules/triggers (time, event, manual) as policy-bound task templates.
  Priorities, budgets, retries and fallback only before process creation; no
  automatic replay after a started process.
- **Workspace/process manager:** retain exclusive target + shared ancestor
  locks and inherited lock descriptors. Make locking semantics explicit per OS;
  do not claim Windows guarantees without implementation and tests. Add
  optional worktree/container isolation as an explicit mode, not a hidden
  default.
- **Sandbox tiers:**
  1. trusted local process with approval and workspace locks (current);
  2. restricted filesystem/network sandbox for review and untrusted tasks;
  3. container/namespace isolation for autonomous computer-use where supported;
  4. fail-closed when the requested tier is unavailable.
- **Recovery:** ownership probes, no-replay policy, clear `blocked`/
  `interrupted`/`completion_uncertain` states; invalid payloads fail closed to
  operator-visible blocked records instead of looping in the queue.

### 3.5 Authorized computer-use layer

Computer use is a first-class, permission-scoped capability broker, not an
implicit side effect of a coding provider.

Capability groups:

| Capability | Examples | Default authorization |
| --- | --- | --- |
| `terminal.run` | argv command in approved workspace, bounded output | Per-task approval; destructive/privileged commands require separate confirm |
| `files.read` / `files.write` | explicit roots, no symlink escape, size limits | User-selected roots; writes require approval unless pre-approved scope |
| `browser.control` | open URL, inspect tab, click/type via Chrome/CDP | Per-session browser profile; external form submission/payment requires confirm |
| `desktop.apps` | open/close/focus approved applications | Allowlist; no silent installation or privilege escalation |
| `desktop.input` | keyboard/mouse actions, bounded hotkeys | Explicit session start + visible indicator + stop control |
| `desktop.screen` | screenshot/window capture | Explicit grant; redact/avoid secrets windows where possible |
| `system.info` | OS, display, network, process facts | Read-only low risk |

Required properties:

- **Permission broker:** grant tokens bound to session, task, capability,
  paths/apps/URLs and expiry; least privilege; revocable; visible audit trail.
- **Approval UX:** DO.IT/Jarvis shows exactly what will happen (app, URL,
  command summary, files, duration). Consequential actions require a human
  confirmation that the model cannot supply.
- **Confidentiality:** screenshots, clipboard, browser content and files are
  local by default. Sending them to a hosted model requires explicit consent.
- **Kill switch:** stop action revokes token, cancels active tool work and
  records an event; no hidden background input after stop.
- **Safety boundaries:** no arbitrary shell strings from model output; commands
  are structured argv; privileged commands, driver/system changes, protected
  branches and production deploys require stronger confirmation; audit every
  action with redacted arguments.
- **DO.IT interop:** expose this layer over the shared local API; DO.IT keeps
  its voice/desktop identity while Ecosystem owns policy, audit and memory.
  Do not edit DesktopAssistant internals from this repository; agree a
  versioned IPC/HTTP contract and test the client in both repos.

### 3.6 DO.IT and Jarvis dashboard

- **DO.IT:** desktop companion for voice and typed instructions. It sends
  requests through the shared API with a scoped identity, receives streamed
  progress, approval prompts and completion/verification events. Voice
  transcription/backend choice must show where audio goes; local Whisper/Ollama
  is preferred for private use. Manual handoff remains fallback until the
  integration is verified.
- **Jarvis dashboard:** one UI for conversation, research with clickable
  citations, coding plans/diffs/tests, tasks, approvals, provider/model status,
  memory controls, scheduled/autonomous work and evidence. It must not expose
  launch/approval authority to a model; approvals are user gestures.
- **Shared sessions:** DO.IT and Jarvis can attach to the same session/task id.
  Dashboard links are private and use in-memory tokens or short-lived scoped
  links; no tokens in logs/URLs persisted on disk.
- **Native OpenJarvis:** keep the terminal chat as the native interface. Replace
  the fragile internal input monkey-patch with a documented OpenJarvis extension
  point if available; otherwise isolate compatibility and fail over cleanly to
  native chat. Keep config merge/backups atomic and TOML-safe.

### 3.7 Research and citations

- **Retrieval service:** explicit web/local document search with per-request
  consent for remote queries; source allowlists, rate limits, robots/terms
  respect and bounded downloads.
- **Evidence records:** each source stores URL/title/retrieved time, content
  digest and bounded excerpt; no fabricated citations. Quotes are checked
  against stored source text.
- **Answer synthesis:** claims link to evidence ids; unsupported claims are
  labeled or omitted. Local-only research can search local documents without
  network.
- **Privacy:** don't send private questions/files to search providers without
  explicit consent; show remote queries before sending where feasible.
- **Dashboard/DO.IT presentation:** clickable citations, source snippets and
  confidence/limitations; research result is evidence, not a model assertion.

### 3.8 Persistent memory

- **Store:** local, private, schema-migrated store (SQLite or embedded local
  file) separate from task payloads; supports namespaces `user`, `project`,
  `session`, `agent`.
- **Records:** fact/preference, summary, source, provenance (client, provider,
  task, timestamp), sensitivity, retention/TTL, user-editable and deletable.
- **Write policy:** memory writes require explicit user action or an approved
  task scope. Model-proposed memories are marked proposed until accepted.
- **Read policy:** retrieval is scoped by project/session and privacy; hosted
  providers receive only selected memory context with visible consent.
- **Deletion:** logical deletion plus vacuum/compaction guidance; never claim
  physical erasure guarantees beyond real storage semantics.
- **Sharing:** DO.IT, Jarvis and OpenJarvis can read approved shared memories;
  provider-specific memory remains namespaced. OpenJarvis's own memory is not
  silently merged or copied.

### 3.9 Autonomous task execution

- **Goal to plan:** reuse deterministic/assisted planning, require explicit
  approval of the full scope or a user-authored standing policy.
- **Triggers/schedules:** time-based (cron-like), event-based (task/workflow/
  file/provider event) and manual; all persisted with bounded records, timezone
  clarity and pause/revoke controls.
- **Durable execution:** queue tasks with approved payloads only when opted in;
  provider revalidation before launch; heartbeat/lease expiry; stuck claims
  become operator-visible `blocked`/`interrupted`, never auto-replayed.
- **Budgets:** time, steps, token/cost (where measurable), output size and
  concurrency; stop on budget exhaustion.
- **Approval policies:** per-action vs standing approvals are explicit; standing
  policies are user-controlled, scoped and revocable, never derived from model
  output.
- **Verification gates:** autonomous completion requires deterministic
  verification when configured; independent review is advisory or required only
  after a real sandbox adapter exists. Required-but-unavailable review blocks
  completion.
- **Observability:** events, metrics, notifications in Jarvis/DO.IT, human
  takeover and stop.

### 3.10 Verification, audit and observability

- Deterministic checks: file change/hash, tests, build, lint, diff, expected
  artifacts; evidence records include method, status, bounded metadata and
  timestamps.
- Independent review: one reviewed sandbox-compatible adapter (local model or
  credential broker) with verified executable identity, bound approved scope,
  artifact hash/digest and deadline. No host credential/network. Distinct
  provider rule and evidence quotes. Keep fixture tests; remove or hide
  unreachable partial policy fields.
- Audit ledger: append-only bounded events for task/workflow/approval/
  provider/computer-use/memory actions with redacted details; local retention
  controls.
- Metrics: aggregate provider outcomes, queue/execution timing, verification
  rates, computer-use counts/denials, memory operations; never persist secrets
  or raw prompts.
- Provider verification UI: show each provider's proven state and last
  verification; a manual "verify inference" action runs a bounded real smoke
  and records the result.

## 4. Data model evolution

Keep additive schema migrations with a version gate. Proposed tables/views
(mapped to roadmap phases):

- `provider_health` / `provider_verifications`: state, reason, provider binary
  identity, model id, last checked/verified, expiry;
- `sessions`, `turns` (ephemeral by default; durable only opt-in);
- `approval_requests`: unified approval id, target type/id, bound scope,
  requester client, status, expiry, decision audit;
- `schedules`, `triggers`: bounded standing plans and pause/revoke state;
- `permission_grants`, `computer_actions`: scoped capabilities and redacted
  action audit;
- `memory_items`, `memory_sources`: provenance, sensitivity, retention,
  proposed/accepted state;
- `research_sources`, `citations`, `claim_evidence`: source digest/text excerpt
  and citation links;
- `review_evidence` (existing): keep validated, add reviewer executable/scope
  binding only when a real review adapter is approved.

Do not store secrets, raw provider prompts or unbounded output in these tables.

## 5. Deployment and compatibility

- Python 3.10+ standard-library hub remains installable via `pip`/`uv`; package
  assets include bundled dashboard and optional runner files.
- Optional Node >= 18 for dashboard/DO.IT companion and Freebuff SDK; enforce at
  readiness and execution. Do not require Node for the core CLI/MCP.
- Local services bind loopback only. Default ports: FCC `8082`, OpenJarvis
  `8000`, dashboard `8765` (configurable), DO.IT integration on an authenticated
  loopback port agreed with DesktopAssistant.
- Platform tiers:
  - Linux: full POSIX locks, supervisor, Bubblewrap review sandbox, launcher,
    computer-use broker after implementation;
  - macOS: POSIX core/locks, no Bubblewrap review until an equivalent verified
    sandbox exists; platform-specific computer-use permissions;
  - Windows: core CLI/MCP/storage, no POSIX supervisor/workspace-lock claim;
    implement native process/lock/computer-use contracts and tests before
    claiming parity.
- Preserve OpenJarvis, DesktopAssistant, FCC and Freebuff as separate projects
  with independent releases and licenses.

## 6. Non-goals

- Building a Linux distribution, kernel, bootable OS or system replacement.
- Replacing OpenJarvis's native chat interface or writing an unrelated chat
  terminal.
- Unrestricted computer control, hidden background input, or model-granted
  permissions.
- Silently sending private files, screenshots, audio or prompts to hosted
  providers.
- Auto-merging experimental branches or rewriting working execution, policy,
  storage or native integration code without tests and review.
