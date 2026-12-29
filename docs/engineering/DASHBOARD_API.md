# Jarvis dashboard and authenticated local API (v1)

## Start and stop

From an installed Ecosystem package:

```bash
jarvis-hub dashboard
# optional port override (0 asks the OS to select a free port)
jarvis-hub dashboard --port 8765
```

Open the private URL printed in your terminal. It has a temporary token in a
URL fragment, not an HTTP query. The dashboard removes that fragment from the
address bar and keeps the token in that browser tab's session storage. Do not
share the link, capture it in screenshots or log it. Ctrl+C stops the service;
a restarted service has a new token, new in-memory approvals and no
conversation history. Task/workflow records in the existing SQLite store and
explicitly saved memories remain.

If the native launcher is installed, reinstall it after upgrading Ecosystem
to add `jarvis dashboard` as an alias. Bare `jarvis` remains the native
OpenJarvis terminal chat. If Bash has a stale function named `jarvis`, inspect
it with `type -a jarvis` and use `jarvis-hub dashboard` directly; do not
overwrite your shell configuration automatically.

Ollama chat reads the engine and default model from the existing OpenJarvis
configuration, or the selected model from Ecosystem preferences. Install/run
Ollama locally and choose an installed model under Models. A local model list
is not proof of inference. Dashboard chat rejects non-loopback URLs and known
cloud model identifiers; it trusts the user-operated local model daemon not to
forward requests. It has no tools or web access. Plan mode uses the
deterministic offline planner and works without Ollama.

## Contract and authorization

- The server binds **127.0.0.1 only**. It is not a remote service and must not
  be proxied or exposed on another interface.
- Every `/v1/` call, including health, diagnostics, SSE streams, task
  submission, cancellation and approvals, requires
  `Authorization: Bearer <process token>`. There is no anonymous privileged
  endpoint.
- Browser calls must use the exact loopback `Host` and, when present, the exact
  local `Origin`. `Sec-Fetch-Site` may be `same-origin` or `none`; cross-site
  browser requests are rejected. `Forwarded` and `X-Forwarded-*` headers are
  rejected. Native clients should omit `Origin`. CORS is disabled.
- POST bodies require a single `Content-Length`, `Content-Type:
  application/json`, exact allowed fields, no duplicate JSON keys, no NaN or
  infinity, and at most 32 KiB. Side-effect endpoints that take no arguments
  (`approve` takes a digest, `deny`/`cancel` take none) accept either an empty
  body or `{}`.
- Paths with a query string or fragment are rejected (400). Unknown paths are
  404; unsupported methods are 405. Responses are JSON bounded at 2 MiB, except
  verified artifact downloads (`text/plain`, bounded at 64 KiB).
- Security headers include `Cache-Control: no-store`, CSP with no inline/remote
  script, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer` and `Cross-Origin-Resource-Policy: same-origin`.
  Request bodies, prompts and tokens are never written to server logs.
- Errors are JSON `{"error":"..."}`. Handle 400, 401, 403, 404, 405, 409, 413,
  415, 428/503-style startup failures, 500 and 503. Error messages do not
  include upstream secrets, prompts or tracebacks.
- The connection pool is bounded (32 active sockets), sessions are bounded,
  approvals expire after 10 minutes, and at most 8 API-submitted foreground
  tasks may be active concurrently. Existing workspace locks still serialize
  overlapping workspaces; a second task in the same workspace returns a failed
  task with `workspace_busy` rather than overlapping.

### Endpoint summary

| Method | Path | Meaning |
| --- | --- | --- |
| GET | `/v1/health` | Authenticated health: version, loopback/auth flags, DB presence/readability, run gate, approval/task counts |
| GET | `/v1/diagnostics` | Authenticated diagnostics: existing `doctor` checks, provider readiness, Node/Python runtime, supervisor state, aggregate metrics; no secret values or token |
| GET | `/v1/overview` | Safe overview metadata for the dashboard |
| GET | `/v1/hq` | Command Centre tracker items, personal dashboard document and state version |
| POST | `/v1/hq/state` | `{"items":[…],"dash":{…}\|null,"base_version":n}`; validated full replace, `409` with the current state if `base_version` is stale |
| POST | `/v1/hq/import` | `{"items":[…],"dash":…}`; idempotent one-way import of browser `localStorage` data, never overwrites server records |
| GET, POST | `/v1/hq/timer` | Persistent focus timer; POST `{"action":"start","minutes":25}`, `pause`, `resume` or `stop`; completed and stopped sessions are kept as history |
| GET | `/v1/hq/activity` | Latest 40 runtime events and the SSE cursor for `/v1/events` |
| GET | `/v1/hq/vitals` | Measured load, memory and disk (null when unavailable) and task counts by state |
| GET | `/v1/hq/status` | State of each part: `dashboard` (database readable), `ai` (`ready`, `no_model` or `unreachable`; checks that Ollama answers and the selected model is installed, runs no inference), `voice` (active provider) and `desktop` (an event stream with `X-Jarvis-Client: desktop` is open) |
| POST | `/v1/hq/command` | `{"text":"/tasks"}`; read-only Ecosystem slash commands only (status, tasks, agents, models, projects, memory search …) |
| GET | `/v1/providers` | Provider discovery/readiness, capabilities, selected provider; probes never claim verified inference |
| GET | `/v1/providers/{id}` | One provider with pros/cons/best-for and readiness |
| POST | `/v1/providers/select` | `{"provider":"openjarvis"}` or `null` for automatic; preference only |
| GET | `/v1/nebius/status` | Optional Token Factory readiness and local UTC attempt allowance; never contacts Nebius or exposes the key |
| GET | `/v1/models` | Local Ollama model discovery; `inference_verified:false` |
| POST | `/v1/models/select` | `{"model":"installed-id"}` or `null` to reset; validated against local discovery |
| GET | `/v1/projects` | Registered projects, existence, active flag and Git branch |
| POST | `/v1/projects` | `{"path":"/existing/dir","name":"optional"}` registers a project |
| POST | `/v1/projects/select` | `{"name":"registered-project"}` selects the active project |
| GET | `/v1/memory`, `/v1/memory/page/{page}` | Four saved entries per page, newest updated first, including expired entries |
| POST | `/v1/memory` | Save explicit user memory: `{"content":"...","category":"fact","scope":"global","project":null}` |
| POST | `/v1/memory/{id}/correct` | Replace the content of a saved memory: `{"content":"..."}` |
| DELETE | `/v1/memory/{id}` | Delete a saved memory by its 16-character ID |
| GET | `/v1/sessions` | Shared in-memory conversation summaries |
| POST | `/v1/sessions` | Empty JSON object creates an ephemeral conversation |
| GET | `/v1/sessions/{id}` | Conversation turns and linked `task_ids` |
| POST | `/v1/sessions/{id}/turns` | `{"text":"...","mode":"plan"|"chat"}`; plan is preview-only, chat is tool-free local Ollama; `nebius` and `nebius_plan` require `"allow_cloud":true` |
| GET | `/v1/sessions/{id}/work` | Conversation-bound provider and computer approvals and bounded retained execution results |
| POST | `/v1/sessions/{id}/computer-request` | `{"text":"list managed processes"}` prepares a typed computer operation for approval; never executes automatically |
| POST | `/v1/sessions/{id}/stop` | `{"turn_id":"active-id"}` stops the active chat turn |
| DELETE | `/v1/sessions/{id}` | Deletes an inactive session with no active linked tasks |
| GET | `/v1/background/status` | Supervisor support, run flag, running and accepting states; no automatic startup |
| GET | `/v1/approvals` | Recent structured approval requests (newest first) |
| POST | `/v1/approvals` | Creates a structured task approval request (see below) |
| GET | `/v1/approvals/{id}` | One approval, its exact scope, scope digest and state |
| POST | `/v1/approvals/{id}/approve` | `{"scope_digest":"<64-hex>"}` approves the exact scope once |
| POST | `/v1/approvals/{id}/deny` | Denies a pending or approved request; empty body or `{}` |
| POST | `/v1/tasks` | `{"approval_id":"...","session_id":"optional"}` consumes the approval and runs the task |
| GET | `/v1/tasks` | Existing foreground/background task metadata (no prompts/output for non-API tasks) |
| GET | `/v1/tasks/{id}` | Task metadata/state events plus retained API result/output/artifact metadata |
| POST | `/v1/tasks/{id}/cancel` | Requests cancellation; idempotent for terminal tasks |
| GET | `/v1/tasks/{id}/logs` | All safe engine runtime events for the task, plus retained output/result for API-submitted tasks |
| GET | `/v1/tasks/{id}/artifacts` | Metadata for a verified artifact retained by an API-submitted task |
| GET | `/v1/tasks/{id}/artifacts/content` | Verified artifact bytes |
| GET | `/v1/tasks/{id}/events` | SSE progress stream for one task |
| GET | `/v1/inference` | The single inference slot: who holds it and who is waiting, with reasons. No prompts or paths |
| GET | `/v1/hq/workflows/{id}/trace` | Command Centre workflow: ordered runtime events and the independent assessment |
| GET | `/v1/workflows` | Existing workflow checkpoint metadata |
| GET | `/v1/workflows/{id}` | One workflow with steps and runtime events |
| GET | `/v1/workflows/{id}/logs` | Workflow metadata and runtime events |
| POST | `/v1/workflows/{id}/cancel` | Cancels an active existing workflow; idempotent when terminal |
| GET | `/v1/workflows/{id}/events` | SSE snapshots until the workflow becomes terminal |
| GET | `/v1/workflows/{id}/artifacts` | Unexpired workflow artifact metadata |
| GET | `/v1/workflows/{id}/artifacts/{artifact_id}` | Verified workflow artifact bytes (provenance, MAC, dependency and SHA-256 rechecked) |
| GET | `/v1/events` | Global SSE stream of safe engine task/workflow runtime events |

Existing CLI and MCP commands remain unchanged and use the same task ledger,
workflow store, provider contracts and workspace/approval policies.

## Optional Nebius turns

`POST /v1/sessions/{id}/turns` accepts
`{"text":"Design a public REST API","mode":"nebius","allow_cloud":true}`
or mode `nebius_plan` for a structured review-only plan. Every request must
contain a fresh boolean consent; authenticated clients must obtain it from
a real user interaction. An optional `specialist` applies only to reasoning.
`use_memory:true` is rejected and no chat history or saved memory is sent.
Private and manual goals are refused in cloud planning. The status endpoint
never connects to the provider. Cloud mode is disabled by default; missing
configuration is 503, invalid consent/input 400 and exhausted local
allowance 429. Accepted turns run asynchronously using existing session states.
A completed turn identifies the requested `model`, `provider:"nebius"` and
optional reported `usage` (prompt and completion tokens). A validated plan
appears in `plan`, with `source:"nebius"`, `executable:false` and approval
required for every step; rejected suggestions use a labeled offline preview.
Stop is cooperative and cannot guarantee that upstream billing stops.
See [Token Factory setup and limitations](NEBIUS_TOKEN_FACTORY.md).

## JARVIS Command Centre (`/`, also `/hq`)

`/hq` is the JARVIS Command Centre from `jarvis (11).html` (planner views, entry editor,
stopwatch and command box included; its prototype seed data, browser storage, client-side
timer and keyword-only replies were replaced by the backend). Items accept the planner
fields `tm` (HH:MM), `p` (1-3), `url` (http/https) and `sub` (up to 20 steps) in `x`.
Speech output is described in [the voice guide](../guides/VOICE.md). Related authenticated endpoints:
`GET/POST /v1/personality`, `GET/POST /v1/hq/proactive`, `GET /v1/hq/proactive/history`;
`GET /v1/voice/status` includes aggregate synthesis metrics without spoken text.
`POST /v1/inference/lease` and
`DELETE /v1/inference/lease/{id}` let DO.IT's own local chat hold the shared inference slot
([guide](../guides/INFERENCE.md)). It reuses the
dashboard token (same tab, or `/hq#token=…`). Projects, agents, hackathons,
internships, planner tasks, the personal dashboard and the focus timer are stored
in the execution database (schema 4: `hq_items`, `hq_documents`,
`hq_focus_sessions`), not in the browser. Saves send the whole tracker with the
version they started from; a stale save is refused with `409` and the page reloads
the authoritative state, so two windows cannot silently overwrite each other.

Existing browser data (`halcyon-hq-v1`, `jarvis-dash-v1`) is imported once. The
import skips items whose id, or kind, title and date, already exist, and only fills
an empty server dashboard; the browser copy is left in place as a backup. No sample
records are seeded.

Every change is a `hq` runtime event, so `/v1/events` updates the activity log and
other windows live. The animated core shows `Connecting` until the event stream
opens, `No session` without a token, `Session expired` when the token is rejected
(JARVIS was restarted) and `Disconnected` when the stream drops; `Executing` while a task runs, `Planning`/`Awaiting approval`/`Task completed`/
`Error` briefly after those task transitions, `Thinking` while a command runs or
the model answers (text that is not a command or an entry request is a chat turn
in one `/v1/sessions` conversation),
`Focus` during a focus session and `Standby` otherwise. Hackathon and internship
items accept optional details (`x`: link, team, round, result, company, role,
interview, follow-up dates and notes).

## Personal memory

Memory is explicit, persistent and local. Authorized clients can use the
Memory workspace or the four endpoints above (zero-based pages) to save,
correct and delete facts, preferences, decisions, knowledge, outcomes or
conversation notes. Global records have `project:null`; project records
require a registered project name and `scope:"project"`. Dashboard writes
accept 1–4096 characters. The CLI storage limit is 64 KiB per entry, with a
500-entry limit per global/project scope. A full scope refuses new writes
instead of silently evicting old data. Corrections replace content in place;
expired entries remain expired and can be deleted. No user or model
conversation is automatically saved.

A local chat turn may include `"use_memory":true` alongside `text`, `mode`
and the optional `specialist`. The default is false; plan mode rejects true.
The backend retrieves at most five keyword-relevant, unexpired, explicitly
user-authored records from global memory and the active project, never other
projects, inference records or known credentials. It includes a bounded JSON
reference block in the local model request and returns `memory_ids` and
`memory_project` on the turn. Reference data cannot authorize an action; chat
has no tools. Memory-enabled turns are excluded from subsequent model
conversation context so recalled information does not carry over when recall
is off or a project changes. Existing visible replies remain in the ephemeral
session until the user deletes it or the service stops.

The store is `memory.db` under `JARVIS_HUB_HOME` (default `~/.jarvis-hub`).
On POSIX the state directory must be private (0700) and user-owned; regular
legacy memory files are tightened to 0600 when safely possible. SQLite is not
encrypted, and neither deletion nor correction guarantees forensic erasure
from old backups, journals or model output. Common credential patterns are
rejected, not a comprehensive data-loss prevention mechanism. Do not save
credentials. Trust the installed local Ollama daemon and model: the loopback
transport checks are not proof that the daemon never forwards data. No
external task/provider integration receives memory automatically.

## Structured approvals and task execution

Task execution is never authorized by the bearer token alone. A client must
create, approve and consume a structured approval that is bound to the exact
launch scope:

1. `POST /v1/approvals` with
   `{"platform":"openjarvis","task":"...","cwd":"...","project":"...","timeout":600,"expected_artifact":"relative/path"}`.
   `platform` and `task` are required. Provide `project` **or** `cwd` (not both);
   if neither is provided, the active project or server working directory is
   used. Platforms are limited to foreground-capable providers (`openjarvis`,
   `claude_code_fcc`, `freebuff`, `codex`) or `auto` (deterministic routing
   based on detected provider availability, task suitability and privacy policy;
   does not authenticate or verify live inference); `desktop_assistant` handoff and the internal
   `review` provider are refused. `task` is 1–4096 printable characters, timeout
   is 1–3600 seconds, and `expected_artifact` is validated as a safe relative
   path.
2. The response has `id`, `state:"pending"`, `created_at`, `expires_at` (10
   minutes), `scope`, the public `plan`, and `scope_digest`. `scope` includes
   the exact platform, mode, task text, absolute working directory, timeout,
   argv and expected artifact. To bind an approval to a conversation, include
   its `session_id` in the original approval request; that ID is part of the
   scope and must match the ID at submission. The digest also covers hidden plan fields such as
   env/stdin so a change to routing/model inputs is detectable; secrets are not
   returned. **Show the user the scope before approval.**
3. `POST /v1/approvals/{id}/approve` with the exact `scope_digest`. A wrong
   digest is rejected (409). Repeated approval with the same digest while still
   approved is idempotent and does not create a second token. `deny`, expiry or
   consumption makes the request unusable.
4. `POST /v1/tasks` with `{"approval_id":"..."}` and optional `session_id`.
   The server atomically verifies `approved` state and expiry, marks the
   approval `consumed` **before** starting the worker, and starts the existing
   `cli._foreground` path with the stored plan. A consumed approval ID is
   permanently replay-rejected (409); concurrent submissions race atomically
   so at most one task starts. Reusing an unknown/expired/denied/pending
   approval fails closed. If a `session_id` is supplied, the task ID is linked
   into that shared session's `task_ids`.
5. The response is `202` with the task metadata, `id`, `approval_id` and, when
   attached, `session_id`. Progress is observable through task status, logs,
   `/v1/tasks/{id}/events`, or `/v1/events`. Cancellation is
   `POST /v1/tasks/{id}/cancel`; it writes the existing cancellation marker and
   the owning runner transitions the task to `cancelled`. Terminal cancellation
   is idempotent and reports `cancellation_requested:false`.

The API layer does not implement a second runner: it validates and binds the
approval, then calls the same `_foreground` orchestration used by the CLI,
which owns task-ledger creation, provider dispatch, workspace locks, fallback
policy and cancellation. Task text, prompts and working directories remain out
of the persistent task ledger. For API-submitted tasks only, bounded output and
result metadata are retained in process memory and erased when the service
stops. API-submitted tasks retain at most the last 128 run records.

## Background tasks

On POSIX, the existing supervisor must be running and the dashboard must have
`JARVIS_HUB_ALLOW_RUN=1`. Use `POST /v1/approvals` with
`{"kind":"background","platform":"openjarvis","task":"...","priority":0,"durable":false}`
and optional `cwd` or `project` and `timeout`. Sensitive tasks, non-OpenJarvis
providers, specialist or session IDs, arbitrary commands and expected artifacts
are refused for this queue. The scope digest binds the approved task, exact
launch argv, executable/workspace identity, timeout, priority and durable
payload choice. Approve and submit through the existing one-time task
endpoints; the scope is revalidated at submission and by the daemon/worker.

The queue returns the supervisor's actual task ID. A lost acknowledgement
consumes the approval: inspect task history before requesting another launch.
No automatic replay occurs. Use the existing task list, detail and cancellation
endpoints to monitor work independently of the dashboard. The queue persists
metadata only unless durable payload storage was explicitly approved; durable
queued work can recover after a supervisor restart. SQLite is not encrypted,
and removal is not forensic erasure. Output is not retained by background
workers. Start/stop the supervisor explicitly through its existing CLI.

## Computer operations

The Computer workspace lists capabilities reported by the local tool engine.
Typed requests in conversations recognize a deliberately narrow grammar, such
as `list managed processes`, `list browser tabs`, `open https://example.com`,
`read /absolute/path`, or `run command: ...`. Unrecognized text is refused,
not passed to a shell or a model. Review the normalized arguments and risk
before granting any operation. The full tool forms support more operations.

- `GET /v1/tools/capabilities`: supported tools and constraints.
- `POST /v1/tools/approvals`: prepare with `tool`, `arguments` and optional
  `session_id`. GET by approval ID to inspect scope and exact digest.
- `POST /v1/tools/approvals/{id}/approve` with `scope_digest`, or
  `POST /v1/tools/approvals/{id}/deny` with an empty object.
- `POST /v1/tools/execute`: consume once with `approval_id` and the original
  `session_id` if present. Poll `GET /v1/tools/runs/{id}` for output and
  status; cancel with `POST /v1/tools/runs/{id}/cancel`.
- `GET /v1/tools/audit`: recent audit metadata and hash-chain verification.
- `POST /v1/tools/emergency-stop`: latch tool execution off, revoke pending
  grants and cancel managed runs. Explicit `POST /v1/tools/emergency-stop/reset`
  is required before making fresh grants; old approvals cannot be replayed.

No chat/model output can grant a tool approval. Tool output is displayed as
untrusted text, does not enter chat context automatically, and is bounded.
A hash chain detects accidental/local edits but is not an independently
anchored tamper-proof ledger. An invalid chain blocks new tool launches;
emergency stop remains available. Computer cancellation and emergency stop
apply to managed operations, not arbitrary external processes or independent
provider tasks. Terminal commands execute with the user's OS privileges and
are not a general sandbox; run only known, trusted commands. Browser actions
are limited to the managed browser profile. Hardware, actual browser profile,
voice wiring and live provider authentication depend on the owner environment.

## Shared sessions and progress

Each session has an ID, creation time, ordered turns and `task_ids`. A turn has
an ID, input, mode, state, timestamps, output, error, model and (for planning)
a structured plan. Plan success means a proposal was produced, never that it
ran. A chat moves through `running`, optionally `stopping`, then
`succeeded`/`failed`/`cancelled`; poll the session every 700–1000 ms while
active. Output is cumulative; treat partial and failed output as incomplete.
Use the same session ID from the dashboard and DO.IT to share conversation
continuity, and pass that session ID when submitting an approved task to share
its task ID too. Session deletion erases it from this process and is refused
while a linked task is active. Limits: 16 sessions, 12 turns per session,
4096 input characters, 24,000 context/output characters, one active chat
globally. Local model generation has a 120-second checked deadline, 30-second
socket inactivity timeout and 2 MiB total NDJSON limit; a blocked read may delay
stop/deadline observation. Stopping does not guarantee remote compute stops.

Chat context includes recent successful chat turns only; plan previews and
incomplete chats are not sent to the local model. No automatic retry, replay
or persistence. The dashboard renders headings, plain text and fenced code
safely, never HTML, clickable citations or executable model content.

### Server-sent events (SSE)

`GET /v1/tasks/{id}/events`, `GET /v1/workflows/{id}/events` and
`GET /v1/events` require the bearer token and exact local Host/Origin, then
return `Content-Type: text/event-stream; charset=utf-8`. No query string is
accepted; use the standard `Last-Event-ID` request header for resumption.
JavaScript browser clients use `fetch()` with the Authorization header (not
`EventSource`, which cannot send Authorization headers).

Frames use standard SSE fields:

```text
id: 12
event: task
data: {"version":1,"type":"task","seq":12,"entity_type":"task","entity_id":"<task-id>","category":"state","state":"running","detail":null,"at":"...","at_ts":123.4,"task_id":"<task-id>"}

```

- Task stream: replays task events (or events after `Last-Event-ID`), then emits
  `event: task_complete` with the terminal task detail (including retained
  output/result for API tasks) and closes. Legacy JSON-only ledgers are
  replayed as state events.
- Workflow stream: emits `event: workflow` snapshots whenever state/steps change
  and closes with `event: workflow_complete` once the workflow is no longer
  `running`/`cancelling`.
- Global stream: starts at the current event cursor unless `Last-Event-ID` is
  supplied, then streams safe runtime events (task/workflow state, verification,
  cancellation, failover and retry). Keepalive comments start with `:` every
  10 seconds.
- Invalid `Last-Event-ID`, unknown task/workflow IDs and unauthenticated
  requests return JSON errors before any stream starts.

## Execution logs and artifacts

- `/v1/tasks/{id}/logs` returns `version`, `task_id`, safe `task` metadata,
  engine `events` (category, state, safe detail, timestamps), retained `output`,
  `result`, `output_available`, and `artifacts`. For CLI/MCP-created tasks the
  output remains unavailable (`output_available:false`) because the existing
  ledger intentionally does not persist task output. Execution events include
  state transitions, verification, cancellation requests, retries and provider
  failover.
- API-submitted tasks with a verified `expected_artifact` retain up to 64 KiB
  of that UTF-8-ish verified file in memory only. `/v1/tasks/{id}/artifacts`
  lists name/SHA-256/size/download; `/v1/tasks/{id}/artifacts/content` serves
  the retained bytes with `ETag` and `X-Content-SHA256`.
- Workflow artifacts are read from the existing authenticated
  `workflow_artifacts` store. Listing returns metadata only. Download calls the
  existing `artifacts.resolve` checks: workflow/step scope, HMAC reference,
  successful direct dependency, expiration, size and SHA-256 integrity. Tampered
  or expired artifacts return 404 and are never served. Download responses are
  `text/plain` with `ETag`, `X-Content-SHA256`, `no-store` and
  `Content-Disposition: attachment`.
- Artifact download endpoints reject unauthenticated requests and path traversal;
  only UUID-scoped stored artifacts are accessible. There is no arbitrary
  filesystem read endpoint.

## Health and diagnostics

- `/v1/health` is fast and non-probing: returns API version, service name,
  `loopback_only:true`, auth mode, elapsed API uptime, database presence and
  readability, whether `JARVIS_HUB_ALLOW_RUN=1` is set, and active/pending
  counts. It never returns the token or filesystem paths.
- `/v1/diagnostics` reuses existing `doctor.run_checks`, `metrics.snapshot`,
  provider readiness and supervisor status. Checks may probe configured local
  services. Secret values and the bearer token are never included. A failing
  provider/service is reported as a warning/failure check, not a server crash.

## DO.IT integration handoff

DesktopAssistant main currently uses `electron/integrations/openjarvis/` and
IPC through `electron/preload.js` (`window.assistant.openjarvis`). It already
has STT/TTS, consent, memory and avatar mechanisms. Integrate the packaged
`jarvis_hub/runners/doit/client.mjs` in the **Electron main process**, not the
renderer. It uses only Node's HTTP client, cannot follow redirects, and exposes
session, memory, approval, task, workflow, project, provider, model, health/diagnostic
and task-stream methods. Keep the token in main-process memory; never expose it
via preload or logs.

```js
import { createCompanion } from './client.mjs';
// Obtain port/token from the owner via a private main-process settings dialog.
const hub = createCompanion({ port: 8765, token: privateToken });
const session = await hub.createSession();
await hub.submit(session.id, recognizedText, 'plan');

const approval = await hub.createApproval({ platform: 'openjarvis', task: recognizedText });
// Show approval.scope.task, approval.scope.cwd and approval.scope.argv to the user,
// obtain explicit consent, then:
await hub.approve(approval.id, approval.scope_digest);
const task = await hub.submitTask(approval.id, session.id);
for await (const event of hub.streamTask(task.id)) {
  // event.event is "task" or "task_complete"; event.data carries safe progress.
  if (event.event === 'task_complete') break;
}
const result = await hub.getTask(task.id);
// Later: hub.cancelTask(task.id), hub.taskLogs(task.id), hub.getSession(session.id).
// On user action: shell.openExternal(hub.dashboardLink(session.id)).
```

Use `plan` by default for voice requests that may change a workspace or external
state. For ordinary conversation choose `chat` explicitly. Never let an
ambiguous voice command approve its own scope; approval must be an explicit
user action after displaying the exact scope. Use existing TTS for a short
summary and show lengthy output/plans in the dashboard. Keep the same session
ID during the process lifetime. On HTTP 401/404 ask the user to reconnect
rather than silently replaying. On 409 replay/expiry, request a fresh approval.

Python native client `jarvis_hub.companion.CompanionClient(port, token)` offers
the parallel contract (sessions, approvals, tasks, task stream, logs, artifacts,
workflows, projects, providers, models, memory, health/diagnostics, dashboard link).
For saved memory, main-process Electron callers have `listMemory(page)`,
`saveMemory(content, category, project)`, `correctMemory(id, content)` and
`deleteMemory(id)`. Python exposes equivalent snake_case methods. A user-authorized
local recall uses `hub.submit(session.id, text, "chat", true)` or Python
`client.submit(session_id, text, mode="chat", use_memory=True)`. Keep recall
off unless the user explicitly requests it; do not let a model select memory
writes or recall on the user's behalf.
Both clients are tested against a real loopback server using deterministic
provider fixtures; DesktopAssistant's renderer, IPC, microphone, TTS and
physical avatar are not wired by this repository slice and remain a separate
reviewed change. No new provider execution permission is added to the desktop
shell; it must still obtain explicit user consent according to its own rules.

## Verification

```bash
python -m pytest -q tests/test_dashboard.py tests/test_local_api.py
python -m pytest -q
node --test tests/doit.test.mjs tests/freebuff.test.mjs
node --check src/jarvis_hub/runners/doit/client.mjs
node --check src/jarvis_hub/dashboard_assets/app.js
python -m compileall -q src
python -m pip wheel . --no-deps --wheel-dir dist
python scripts/check_install.py dist/jarvis_hub-*.whl
```

The integration suite covers real loopback HTTP, two independent authenticated
clients sharing conversation and task state, approval scope binding and replay
rejection, concurrent submissions/cancels, cancellation of a running task,
SSE progress, task and workflow artifact retrieval, logs, provider/project/model
metadata, health/diagnostics, malformed/CSRF/DNS-rebinding requests, the
Node DO.IT client and the unchanged CLI/MCP paths. Browser, live Ollama/FCC/
Freebuff inference and DesktopAssistant IPC/voice remain environment-dependent
and are not claimed as live-verified by fixture tests.

## Screen questions (local only)

Off until enabled. One capture per question through the desktop portal (the operating system shows its
own permission or picker dialog); the picture is held in memory for at most two minutes, used once and
never written to disk, stored in memory or sent anywhere but the local Ollama model. Text is read with
local OCR (tesseract) when the screen has readable text; otherwise the picture goes to the model.
Screen text is passed as untrusted content, and the request carries no tools.

| Method | Path | Body | Result |
|---|---|---|---|
| GET | `/v1/screen` | | `{enabled, model, local, ocr, live, stored}` |
| POST | `/v1/screen/settings` | `{enabled}` | status; turning it off drops any held capture |
| POST | `/v1/screen/capture` | `{select?}` | `201 {id}`; `403` when off or refused by the desktop |
| POST | `/v1/screen/ask` | `{id, question}` | `{answer, via: "text"|"image", model, local, seconds}` |
