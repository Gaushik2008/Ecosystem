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

## Consolidation status (2026-12-25)

DO.IT and EMO stay in the separate DesktopAssistant project and connect to Ecosystem
through the authenticated loopback API described above. They were **not** moved into
this repository.

- Moving is technically simple: DesktopAssistant is about 2.5 MB of source and 90
  commits, MIT-licensed by the same owner, and `git subtree add` would keep its full
  history. The app id, settings, memory and user data paths would not change.
- It was not done because DesktopAssistant is a **private** repository and Ecosystem is
  **public**. Moving it would publish DO.IT's source and its whole history, which cannot
  be undone without rewriting public history. That is the owner's decision.
- The GitHub repository is archived (read-only) and was left archived. The local
  repository holds three commits that are not on GitHub, on
  `feature/doit-emo-integration`: workflow moods, dashboard reconnection, and the
  recovered privacy panel.

Audit of the older DesktopAssistant branches:

| Branch | Unmerged commits | Result |
| --- | --- | --- |
| `claude/privacy-local-voice` | 1 | Privacy panel recovered (list and withdraw session approvals, local activity log). Its local-voice part was not taken: whisper.cpp listening already exists |
| `claude/jarvis-consent-alignment` | 0 (same change already present) | Nothing to recover |
| `fix/full-sentence-listening` | 1 | Superseded: the current recorder already extends the wait for short utterances |
| `feat/offline-windows-stt` | 1 | Not taken: Windows-only System.Speech path, replaced by the cross-platform whisper.cpp engine and not testable on this Linux machine |
| `feature/doit-emo-robot` (PR #2, still open) | 0 | Fully contained in DesktopAssistant `main`; the PR cannot be merged or closed while the repository is archived |
