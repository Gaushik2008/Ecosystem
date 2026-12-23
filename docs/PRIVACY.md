# Privacy and temporary conversations

## Temporary conversations
- A temporary session is created only through the authenticated local API with `temporary: true`.
- The backend enforces the flag. Temporary sessions are left out of `GET /v1/sessions` (ordinary conversation history).
- Automatic memory extraction is skipped for temporary sessions, so no personal memory is stored.
- Temporary sessions stay in server process memory only. A restart removes them.
- Recall that the user turns on is read-only for the turn. It does not write memory.
- Temporary sessions cannot recall saved memory or create persistent task/computer-operation records. Use a normal conversation for approved operations.
- Discard the temporary conversation in the dashboard when finished; switching conversations requests confirmation before discarding it. A restart clears any remaining in-memory sessions.

## Automatic memory extraction
- Off by default. The owner turns it on in the Memory view (`POST /v1/memory/extraction`).
- Runs locally with fixed patterns. It does not send text to an external provider.
- Reads only the user's own successful local chat message, not assistant output. Nebius turns, temporary sessions, cancelled turns, and turns whose active project has changed are excluded.
- Sensitive values are skipped. Duplicate memories are not created again.
- A statement that overlaps an existing different memory is reported as a conflict and not saved.
- Memory is stored in the active project scope, so it does not leak to another project.
- Provenance records the conversation turn ID. Memory content is never used as authorization or instruction.

## Provider-side retention
- Local chat uses the local Ollama server on this machine.
- If a deployment routes text to an external provider (for example Nebius Token Factory when the user grants explicit per-request consent), that provider receives the prompt.
- Nebius turns send only the approved current prompt and optional curated specialist guidance. No saved memory, prior conversation, project files, execution logs or tool output is attached automatically.
- Temporary conversations cannot control what an external provider retains. Provider-side logs and retention follow that provider's policy and are outside this application's control.
