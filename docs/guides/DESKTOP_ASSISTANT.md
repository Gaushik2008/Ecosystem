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
