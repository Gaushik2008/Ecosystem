# Shared local conversation history

Use these commands in the Command Centre. EMO benefits when connected to the same hub and using its chat endpoint. Independent providers, screen analysis and temporary hub sessions stay separate.

- `continuity on` starts saving ordinary successful local exchanges in the hub database. Off by default. Up to 256 exchanges total, with up to 2,000 characters of each reply. Context selection uses recent and relevant turns in the active project. Past model answers may be stale.
- `continuity status` shows the total. `continuity clear` removes saved exchanges across all projects. `continuity off` also disables future writes. Open sessions keep their history until deleted or closed. These commands do not remove separate saved facts, backups or SQLite remnants.
- The database inherits the hub storage policy. Without encrypted storage the text is readable on disk. Secret detection is incomplete. Keep credentials out of chat.
- `proactive on` enables reminders and dashboard suggestions with quiet hours and a rate limit. `proactive status` shows the settings. `proactive off` stops suggestions. Use `reminders off` to stop regular reminders too. Leave the hub running and dashboard connected for live suggestions.
- Project names and open planner entries provide context on relevant local questions. No repository contents are read.
- Optional local reasoning model: set JARVIS_HUB_DEEP_MODEL to an installed local Ollama model before starting the hub. If absent or cloud-tagged, the normal model remains selected.
- `Ask NVIDIA compare BFS and DFS` requests deeper public reasoning automatically. `Ask NVIDIA deep: explain recursion` explicitly selects deep routing. Requires enabled NVIDIA access, an eligible model and a working key in the hub. Only the current approved public query is sent. No conversation history is attached.
