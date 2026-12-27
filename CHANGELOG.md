# Changelog

## Unreleased

- Screen questions, on this computer only: `/v1/screen` captures once per question through the desktop portal, reads text with local OCR or sends the picture to the local model, and keeps nothing. Off until enabled.

## 2026-12-26 — Conversation, accurate status, permanent blue theme

### Fixed

- **Ordinary conversation no longer opens the Task / Project / Agent / Hackathon / Internship
  question.** Cause: every sentence the Command Centre did not recognise as a command was treated
  as a new tracker entry. Now an entry is drafted only when the words ask for one ("add", "remind
  me to", "task:", a tracker log such as "drank 2 glasses", or an instruction with a date). The
  type is inferred and shown in the summary, where it can be changed; nothing is saved before you
  agree. Everything else goes to the selected local AI model in one conversation, so the model
  sees the earlier turns. Greetings are answered by the model, not by a fixed sentence.
- "do you …" no longer starts an agent run. "remember that …" saves a memory. Tracker questions
  ("what is due this week?") are still answered from the tracker.
- In the Graph tab, keyboard focus and the last announcement survive the redraw that happens when
  saved memories and projects arrive.
- The first reply after a restart no longer fails with "Local response failed" when Ollama needs
  more than 30 seconds to load the model on a busy laptop; chat now waits up to the two-minute limit.
- `jarvis-hub start` reports the EMO desktop app as already running, instead of failed, when a
  copy started elsewhere is on screen.
- A double Enter or double click sends one request, and a timer phrase is logged once.
- **The Offline label.** Cause: it only meant "the event stream is not connected", which also
  covered a link whose token was rejected after JARVIS was restarted. The state now says which it
  is: Connecting, No session, Session expired or Disconnected. The boot line no longer says
  "online" when the page is not connected.
- **Messages on the assistant chat page disappeared by themselves.** The idle sync that runs every
  3.5 seconds cleared whatever message was showing ("Task submitted · queued", "Saved to
  memory."). It no longer touches messages. This was also the cause of the intermittent CI failure
  in `test_execution_and_computer_controls_browser`.
- **Starting JARVIS twice.** A taken port no longer ends in `AttributeError: ... 'workflows'`
  (shutdown ran before the server was built). If a healthy JARVIS is already running for you, the
  second start prints its link and exits; otherwise it names the port conflict.

### Added

- **`jarvis-hub start`**: one command starts JARVIS (the API and the Command Centre are one
  process), starts the EMO desktop app, and opens the Command Centre in the browser. Whatever is
  already running is reused. `jarvis-hub stop` stops what `start` started. The EMO folder comes
  from `--doit-dir`, `JARVIS_HUB_DOIT_DIR` or `doit.cwd` in `~/.jarvis-hub/stack.json`.
- `GET /v1/hq/status`: dashboard, AI model (Ollama reachable and the selected model installed),
  voice, and the DO.IT/EMO desktop app, each reported separately. Shown in System → This computer
  and in the tooltip of the state word; a change is written to the activity log.
- DO.IT/EMO names itself on its event stream (`X-Jarvis-Client: desktop`) so the status can say
  whether it is connected.

### Changed

- **Replies start in seconds, not minutes.** The selected model is a reasoning model and wrote
  hundreds of hidden tokens before its first word (measured: 165 s to the first word, 0.7 s with
  reasoning off). Chat now asks Ollama for no hidden reasoning and for answers of a few sentences.
  `JARVIS_HUB_CHAT_THINK=1` turns reasoning back on.
- The Command Centre shows and speaks a reply while the model is still writing it, and speech
  starts at the first clause when the first sentence is long.
- The interface stays blue in every state. The red and amber recolouring for errors and focus and
  the colour shift in the state-change animation are gone; states show through the animation and
  the state word. Red is kept for the state word during an error and for late entries.

## 2026-12-26 — Kokoro Heart as the default voice

### Added

- **Kokoro 82M v1.0 with the `af_heart` voice** as the default voice for JARVIS, DO.IT and EMO: on
  this computer's CPU, no API key, no quota, no subscription, offline after one install
  (`scripts/setup_kokoro.sh`, about 0.8 GB outside Git, checksums pinned).
- One shared worker process holds the model (`kokoro_worker.py`): started in the background with
  the dashboard, stopped after 10 idle minutes or at shutdown, restarted by itself after a failure.
- System → Voice shows the active and preferred provider, the Kokoro model and its state, a Kokoro
  voice choice, and a **Stop speech** button. No new tabs or other visual changes.
- Text sent to a local voice is reworded where a voice would misread it (ISO dates, 24-hour times,
  units, "e.g.", version numbers, JARVIS, DO.IT, JSON, SQL). File paths are not read out.
- `POST /v1/inference/lease/{id}/renew`, and DO.IT renews its lease every minute: a long reply no
  longer loses the shared inference slot after 180 seconds.
- `scripts/bench_voice.py` measures Kokoro and Piper through the code JARVIS speaks with.

### Changed

- Voice order: your choice, then Kokoro, then the fallback you chose (Piper Cori by default), then
  the browser voice. The paid cloud voice is used only when you select it yourself.
- A saved "Amelia" preference with cloud speech never allowed (the old default) now means Kokoro.
  Saved mute, volume, speed and explicit voice choices are kept.
- The first spoken piece of a reply is a single sentence, so speech starts sooner; a long reply is
  read for about eight pieces and then says the rest is on screen.
- Phrase cache: fixed interface phrases are kept from their first use; text with digits, "@" or
  "/" is never kept; entries are tied to model, voice and speed.

### Not done

- Speech is sentence-level incremental, not true audio streaming.
- Whether the voice sounds the same as the official demo is for you to judge by ear; the voice
  data is byte-identical to the official `af_heart`.
- The 8-bit and 16-bit ONNX models were not measured on an idle machine and are not used.

## 2026-12-26 — Exact Command Centre as the landing page

### Changed

- JARVIS opens on the Command Centre: `/` now serves it (`/hq` still works) and the assistant
  chat page moved to `/assistant`. Chat-session links made earlier (`/#token=…&session=…`) are
  forwarded to `/assistant`.
- Home matches `jarvis (11).html` again: the header "Assistant" link and the CPU, memory, disk
  and agent-count lines moved to the System tab; right-column panels fade in with the
  reference delays.
- All font weights the reference loads are bundled (Chakra Petch 300/500/700, JetBrains Mono
  300/500, Manrope), so text and chart labels match on computers without those fonts.

### Still different from the reference, on purpose

- The System tab, and the "Voice on" and "Talk" buttons beside the command chips: voice and
  backend settings have no place in the reference file.

### Not done

- The exact Amelia voice is still not verified: ElevenLabs refuses voice lookups without an
  account key, and none has been provided.

## 2026-12-26 — Voice polish

### Added

- Spoken replies on the assistant page (`/`), through the same speaker as the Command
  Centre (`speech.js`): same voice, mute and one-speaker rule.
- Sentence-by-sentence speech: the first sentence starts while the rest is still being
  written or generated; code, Markdown marks, tables and raw links are not read out.
- ElevenLabs setup in the System tab: key stored in an owner-only file on the server,
  connection test that validates the voice ID and shows plan usage without spending
  credits, and a daily cloud character limit.
- Small private cache for short phrases that repeat, with a clear button.
- `POST /v1/inference/lease`: DO.IT's own local chat now waits for the shared inference slot.
- Knowledge graph from the keyboard: step through nodes with `.` and `,`, Home to fit,
  Escape to clear, each node announced to screen readers. The Undo button has a name.

### Changed

- Speech is on by default for new installations; a saved mute is kept. Nothing is spoken
  on page load, and an announcement sent to several windows is spoken once.
- Interrupted or superseded speech requests are cancelled in the browser and skipped by the server.
- The core's `Speaking` state no longer replaces `Awaiting approval`, `Executing` or an error.

### Not done

- The exact Amelia voice is still not verified: no ElevenLabs key has been provided.
- Audio is not streamed within a sentence.

## 2026-12-25 — Command Centre from `jarvis (11).html`, shared voice

### Added

- The Command Centre (`/hq`) now follows `jarvis (11).html`: planner with list, week and
  month views, board view with drag and drop, entry editor (time, priority, link, notes,
  steps, repeat), quick add with natural dates, search and filters, undo, the 25/5
  stopwatch and the ask-then-confirm command box. All of it saves to the execution
  database; nothing operational is kept in the browser.
- The design's fonts (Manrope, Chakra Petch) are served by the dashboard itself, so the
  page looks like the reference without contacting a font service.
- Shared speech output (`voice_tts.py`, [guide](docs/guides/VOICE.md)): optional ElevenLabs
  "Amelia" voice, local Piper voice (`scripts/setup_local_tts.sh`), browser voice as the
  offline fallback. Voice settings in the System tab, stored on the server and shared with
  DO.IT. One speaker at a time across the Command Centre and DO.IT.
- `POST /v1/voice/speak`, `/v1/voice/settings`, `/v1/voice/stop`; `speech` in `GET /v1/voice/status`.

### Changed

- Speech on/off moved from the browser to the server; an existing "Voice on" choice is
  carried over once.
- `POST /v1/hq/state` also returns `spawned` (recurring tasks created by that save).
- The core shows `Transcribing` while speech is being recognised.

### Not done

- The exact Amelia voice has not been run: it needs a paid ElevenLabs plan and your key.
- The assistant page (`/`) has no speech output; only `/hq` and DO.IT speak.

## 2026-12-25 — Final stabilisation

### Added

- Shared inference slot (`inference.py`): one AI inference at a time across chat, agent
  tasks, workflow steps and background tasks, in every JARVIS process. Requests queue in
  arrival order, show why they wait, can be cancelled while queued and release the slot
  after errors, timeouts, shutdown or a crash. `GET /v1/inference` shows the queue.
- [Hardware checklist](docs/guides/HARDWARE_CHECKLIST.md) for the checks that need a person.

### Changed

- Agents in different folders no longer run at the same time; a parallel workflow policy
  still orders steps but launches one agent at a time.

## 2026-12-25 — Lightweight NOCA integration

### Added

- Independent, deterministic workflow assessor (`assessor.py`): a Command Centre
  workflow succeeds only when every step's completion criterion is supported by its
  recorded task evidence. The verdict is in the report and in the workflow panel.
- Resource-aware scheduling: workflow steps wait while memory is short, the system is
  overloaded or a chat reply is active, and show why.
- `GET /v1/hq/workflows/{id}/trace`.
- [NOCA audit](docs/NOCA_INTEGRATION.md): what was reused, added and rejected.

### Changed

- One agent step at a time, in one workflow at a time (was two parallel steps).

## 2026-12-25 — JARVIS Command Centre completion

### Added

- Command Centre (`/hq`, from `jarvis (9).html`) backed by the execution database
  (schema 4): tracker, personal dashboard, focus timer with history, live updates over
  `/v1/events`, measured vitals, event-driven core states, a System tab, detail fields
  for hackathons and internships, and a knowledge graph linked to memories and repositories.
- Agent execution through the existing approval gate, and multi-step workflows
  (`hq_workflows`): per-step scopes, plan and step approvals, pause, resume, cancel,
  retry, crash recovery, verified results.
- Recurring tasks, opt-in reminders with quiet hours, health alerts and a daily briefing.
- Hybrid semantic memory with local embeddings, temporal intent, explicit supersession,
  and a dev/held-out benchmark (held-out recall@1 0.909, recall@3 1.0, MRR 0.944).
- Local speech recognition with whisper.cpp (shared with DO.IT): push-to-talk, voice
  activity detection, microphone selection, an optional wake word, and the browser
  recogniser as a consented fallback.
- `jarvis` launcher verbs `tasks`, `models`, `logs` and `eco <cmd>`.
- `scripts/clean_install_e2e.py` (also a CI job), `scripts/perf_measure.py`, and the
  memory benchmarks.

### Fixed

- The dashboard removes its discovery file on SIGTERM.
- The workflow runner no longer polls every second when idle (idle CPU 0.2 % → ~0 %).
- The schema-4 migration copies event columns by name.
- The command-bar allowlist compares subcommands case-exactly.

## 2026-12-23 — Hackathon readiness pass

### Added

- Operating profiles (`hackathon`, `local`, `hybrid`; default `hybrid`) with
  `jarvis-hub profile` and `/v1/profile`.
- Local AI operations: `jarvis-hub local status|warmup|unload`, hardware
  detection, Ollama discovery, model recommendation, context size
  (`JARVIS_HUB_LOCAL_CONTEXT`), `/v1/local/status`.
- Usage/cost ledger `model-usage.json` (`usage.py`), `jarvis-hub costs`,
  `/v1/costs`, estimated cloud cost from optional per-million prices.
- Nebius adapter extensions: SSE streaming (`stream_complete`,
  `ask --stream`, dashboard mode `nebius_stream`), fast/reasoning model roles
  (`--role`), configurable timeout, model discovery (`models --approve`),
  connection check (`connect --approve`), opt-in `tools` / `tool_choice` and
  `response_format`, token/cost recording.
- Memory evaluation module with 1,080 deterministic read-only memory
  operation scenarios; evaluation total is now 2,080 checks.
- Docs: implementation audit, feature matrix, roadmap, verification report,
  hackathon readiness, Nebius integration, local AI, demo script, judge Q&A,
  known limitations, `.env.example`, SECURITY, CONTRIBUTING.
- DO.IT Linux packages built and verified (AppImage, deb, linux-unpacked).

### Changed

- `dashboard_chat.stream_reply` passes `num_ctx` and records local usage.
- Companion and DO.IT runner consent validation includes `nebius_stream`.
- Dashboard adds the streamed Nebius mode and consent text.
- `supervisor.py` forwards `OPENJARVIS_CONFIG` to the supervisor child;
  provider isolation rejects cloud/invalid model names.
- README updated for new commands and evaluation count.

### Fixed

- Duplicate HTML id in DO.IT (`private-encrypt-details`).
- Removed unused `pet.css`; package verifier checks `src/web/emo.js`.
- Restored missing `better-sqlite3` install and added `hasInstallScript` to
  `package-lock.json` metadata.

### Not included

- Live Nebius inference (no API key on machine).
- Git push, deployment, paid cloud provisioning.
- Fresh GUI screenshots or browser test run.
