# DO.IT and EMO with Ecosystem

DO.IT (DesktopAssistant) is the desktop companion. EMO is its animated robot.

- **Connection:** DO.IT reads the dashboard's port and token from
  `~/.local/share/jarvis-hub/dashboard.json` (or `JARVIS_HUB_HOME`) and re-reads them
  on every reconnect, so restarting the dashboard is fine.
- **Mood:** DO.IT follows `/v1/events` and maps every Ecosystem task and Command Centre
  workflow to EMO's moods: working, waiting for approval, success, error, reconnecting
  and offline.
- **Speech ownership:** these events change the mood only. DO.IT speaks for its own
  voice turns, and the Command Centre speaks for its own commands, so a response is
  never spoken twice.
- **Missed events:** event ids persist across dashboard restarts, and DO.IT resumes from
  the last one it saw.
- **Shared speech engine:** the same whisper.cpp build in `~/.cache/doit-asr` serves both apps.

Verified on the real desktop session with
`ECOSYSTEM_DIR=../Ecosystem node scripts/e2e-electron-ecosystem.cjs`. It uses the real
Electron app, a real dashboard and a throwaway profile. Checked: launch, EMO states
through a task, dashboard stop (reconnecting, offline) and restart, window move and size
control through Electron's API, and clean close. A mouse drag on the transparent overlay
and a window screenshot on this Wayland compositor were not automated.

## DO.IT stays private (decided 2026-12-25)

DO.IT and EMO stay in the separate, private DesktopAssistant project. Its source and
history are not in this repository and must not be added to it. The only connection is
the local interface below.

**Local interface.** DO.IT talks to Ecosystem over the authenticated loopback API only:

- It reads the port and token from `dashboard.json` in `JARVIS_HUB_HOME`
  (default `~/.local/share/jarvis-hub`), a private file, on every connect.
- It uses `GET /v1/events` (moods), the session, approval and task endpoints (work it
  hands to Ecosystem) and may read `GET /v1/inference` (whether the model is busy).
  All are described in [the API reference](../engineering/DASHBOARD_API.md).
- Work DO.IT sends to Ecosystem goes through the same approvals and the same
  [single inference slot](INFERENCE.md) as any other task.

**State of the private project.** The GitHub repository is archived (read-only) and was
left that way. The local repository has three commits that are not on GitHub, on
`feature/doit-emo-integration`: workflow moods, dashboard reconnection and the recovered
privacy panel. A full local backup of every branch and stash was made on 2026-12-25 and
restored once as a test; it lives outside any repository, in the owner's home folder.

Audit of the older DesktopAssistant branches:

| Branch | Unmerged commits | Result |
| --- | --- | --- |
| `claude/privacy-local-voice` | 1 | Privacy panel recovered (list and withdraw session approvals, local activity log). Its local-voice part was not taken: whisper.cpp listening already exists |
| `claude/jarvis-consent-alignment` | 0 (same change already present) | Nothing to recover |
| `fix/full-sentence-listening` | 1 | Superseded: the current recorder already extends the wait for short utterances |
| `feat/offline-windows-stt` | 1 | Not taken: Windows-only System.Speech path, replaced by the cross-platform whisper.cpp engine and not testable on this Linux machine |
| `feature/doit-emo-robot` (PR #2, still open) | 0 | Fully contained in DesktopAssistant `main`; the PR cannot be merged or closed while the repository is archived |

## Shared voice

When the dashboard is running, DO.IT speaks through `POST /v1/voice/speak` as owner `doit`:
the same voice (Kokoro `af_heart` from the one shared model, by default), volume, rate and mute switch as the Command Centre, and it stops when the
Command Centre starts speaking (and the reverse). With the dashboard stopped, DO.IT uses its
own voice as before. Speech is on by default, so DO.IT speaks without setup; mute in either
app silences both. DO.IT's own local chat also waits for the shared inference slot
([one inference at a time](INFERENCE.md)). These changes are committed locally in DesktopAssistant only; that
repository is archived and private. See [voice](VOICE.md).
