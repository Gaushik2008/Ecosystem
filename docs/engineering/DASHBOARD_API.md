# Jarvis graphical dashboard and companion API (v1)

## Start and stop

From an installed Ecosystem package:

```bash
jarvis-hub dashboard
# optional port override (0 asks the OS to select a free port)
jarvis-hub dashboard --port 8765
```

Open the private URL printed in your terminal. It has a temporary token in a
URL fragment, not an HTTP query. The dashboard removes that fragment from
the address bar and keeps the token in that browser tab's session storage.
Do not share the link, capture it in screenshots or log it. Ctrl+C stops the
service; a restarted service has a new token and no conversation history.

If the native launcher is installed, reinstall it after upgrading Ecosystem
to add `jarvis dashboard` as an alias. Bare `jarvis` remains the native
OpenJarvis terminal chat. If Bash has a stale function named `jarvis`,
inspect it with `type -a jarvis` and use `jarvis-hub dashboard` directly;
do not overwrite your shell configuration automatically.

Ollama chat reads the engine and default model from the existing OpenJarvis
configuration, or the selected model from Ecosystem preferences. Install/run
Ollama locally and choose an installed model under Models. A local model
list is not proof of inference. Dashboard chat rejects non-loopback URLs and
known cloud model identifiers; it trusts the user-operated local model
daemon not to forward requests. No tool or web access is provided. Plan mode
uses the deterministic offline planner and works without Ollama.

## Contract and authorization

The server binds **127.0.0.1 only** on one port. All `/v1/` calls require
`Authorization: Bearer <process token>`. Browser calls must use the exact
local origin and Host. Native clients should omit Origin; CORS is disabled.
POST request bodies require `Content-Type: application/json`, exact fields,
one Content-Length, and at most 32 KiB. Responses are JSON, bounded at 2 MiB.
Errors have an `error` field; handle 400, 401, 403, 404, 409, 413, 415 and 503.
The unauthenticated root and static assets contain no user data. Do not
expose the server by proxying it to a remote interface.

| Method | Path | Request / meaning |
| --- | --- | --- |
| GET | /v1/overview | Provider probes, safe task/workflow records, registered projects, preferences, aggregate metrics; individual unavailable views are null with errors |
| GET | /v1/models | Local Ollama model discovery; inference not verified by the probe |
| POST | /v1/models/select | `{"model":"installed-id"}` or null to reset |
| POST | /v1/providers/select | `{"provider":"openjarvis"}` or null for automatic; preference only |
| POST | /v1/projects/select | `{"name":"registered-project"}`; preference only |
| GET | /v1/tasks/{id} | Existing task metadata and state events; no task text/output |
| POST | /v1/sessions | Empty JSON object creates an ephemeral session |
| GET | /v1/sessions | IDs, titles (first prompt preview), times, state, turn counts |
| GET | /v1/sessions/{id} | Full in-memory session including turns |
| POST | /v1/sessions/{id}/turns | `{"text":"your request","mode":"plan"}` or chat; returns session snapshot |
| POST | /v1/sessions/{id}/stop | `{"turn_id":"active-id"}`; marks stopping, then cancelled once worker exits |
| DELETE | /v1/sessions/{id} | Deletes inactive session |

No endpoint launches agents, executes shell commands, reads arbitrary files,
starts services, approves work, cancels existing CLI jobs, pushes code or
deploys. This is an intentional authorization boundary. The existing CLI/MCP
continues to handle those capabilities. Selecting a provider in the dashboard
affects the existing routing preference, not the Ollama-only conversation or
offline capability-ranked plan.

## Shared sessions and progress

Each session has an ID, creation time, and ordered turns. A turn has an ID,
input, mode, state, creation timestamp, output, error, model, and (for
planning) structured plan. Plan success means a proposal was produced,
never that its steps ran. A chat moves through running, optionally stopping,
then succeeded/failed/cancelled. Poll the session every 700–1000 ms while
active. Output is cumulative; render new suffixes only, treat partial and
failed output as incomplete. Use the same session ID from the dashboard and
desktop companion to maintain continuity. A session's deletion erases it
from this process. The service limits 16 sessions, 12 turns per session,
4096 input characters, 24,000 context and output characters and one active
chat globally. Local model generation has a 120-second checked deadline,
30-second socket inactivity timeout and 2 MiB total NDJSON limit; a blocked
read may delay stop/deadline observation. Stopping does not guarantee remote
or daemon-side compute has immediately stopped.

In-memory chat context includes recent successful chat turns only;
plan previews and incomplete chats are not sent to the local model. No
automatic retry, replay or persistence. The dashboard displays headings,
plain text and fenced code safely, not full Markdown, clickable citations
or model-generated executable content.

## DO.IT integration handoff

DesktopAssistant main currently uses `electron/integrations/openjarvis/`
and IPC through `electron/preload.js` (`window.assistant.openjarvis`).
It already has STT/TTS, consent, memory and avatar mechanisms. Integrate
the new packaged `jarvis_hub/runners/doit/client.mjs` in the **Electron main
process**, not renderer. It uses only Node's HTTP client and cannot follow
redirects; tests exercise planning, auth, and malformed responses.

```js
import { createCompanion } from './client.mjs';
// Obtain port/token from the owner via a private main-process settings dialog.
// Keep the token in main-process memory. Never expose it via preload or logs.
const hub = createCompanion({ port: 8765, token: privateToken });
const session = await hub.createSession();
await hub.submit(session.id, recognizedText, 'plan');
// Later: hub.getSession(session.id), poll progress, hub.stop(session.id, turnId).
// On user action: shell.openExternal(hub.dashboardLink(session.id)).
```

Use `plan` by default for voice requests that may change a workspace or
external state. For ordinary conversation choose `chat` explicitly, after
indicating the local model context. No ambiguous voice command should reach
a destructive execution path. Use the existing TTS to communicate a short
summary, never an unverified completion claim; show lengthy responses and
plans in the dashboard. Keep the same session ID during the process lifetime.
On HTTP 401/404 ask the user to reconnect rather than silently replaying.

Python native client `jarvis_hub.companion.CompanionClient(port, token)` offers
the parallel contract (create/list/get/submit/stop/overview/dashboard_link).

These clients are implemented and tested against deterministic fixtures.
DesktopAssistant itself was inspected read-only; its renderer, IPC, microphone,
TTS and physical avatar are **not yet wired or verified** with this API. A
separate, reviewed DesktopAssistant change is needed. The API deliberately
does not broaden the existing desktop shell/consent permission model.

## Verification

```bash
python -m pytest -q tests/test_dashboard.py
node --test tests/doit.test.mjs tests/freebuff.test.mjs
node --check src/jarvis_hub/dashboard_assets/app.js
# Optional real Chromium browser test; also configured as a hosted CI job.
python -m pip install playwright==1.62.0
python -m playwright install chromium
ECOSYSTEM_BROWSER_TEST=1 python -m pytest -q tests/test_dashboard_browser.py
```

Browser tests use isolated synthetic data and a fake Ollama protocol,
not a live model. See the [audit](UNIFIED_PLATFORM_AUDIT.md) for limitations.
