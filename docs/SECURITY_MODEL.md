# Security Model

Date: 2026-12-24
Scope: Ecosystem (`jarvis_hub`) and DO.IT (`DesktopAssistant`)
Related: [PRIVACY.md](PRIVACY.md), [engineering/SECURITY_REVIEW.md](engineering/SECURITY_REVIEW.md), root [SECURITY.md](../SECURITY.md)

## 1. Assets and trust boundaries

Assets:
- Personal memory and chat content
- API keys (`NEBIUS_API_KEY`, Gemini key, NVIDIA key)
- Local files and runnable commands
- Task, workflow and approval ledgers
- Usage and budget state

Trust boundaries:

| Boundary | Untrusted side | Control |
| --- | --- | --- |
| Model output → execution | Model text is data | Plans are validated and review-only. Tool calls are validated against supplied names and returned as data, never executed |
| Provider process → host | Provider binaries | Per-execution private config, isolated environment, approval-bound argv, no shell strings |
| Cloud request | Internet / Nebius endpoint | Off by default; consent per request; only current prompt sent; one request, no retry, no redirect; profile host check |
| Local API | Other local processes / browsers | Loopback bind `127.0.0.1`, random per-process bearer token, discovery file |
| Tool call → filesystem | Untrusted path arguments | Canonical path checks, protected roots, symlink-safe open, size limits |
| Web/browser content | Remote page content | Treated as untrusted data; SSRF blocks for private and metadata addresses; robots check for browser navigation |

## 2. Secure defaults

- Local Ollama on loopback is the default inference path.
- Nebius Token Factory is disabled unless `JARVIS_HUB_NEBIUS_ENABLED=1`, a key
  and a model are set, the operating profile allows it, and the user gives
  per-request consent.
- NVIDIA NIM is explicit opt-in. No provider failure falls back to another
  provider.
- No task or workflow runs without explicit approval.
- DO.IT runs a privacy classifier: confidential requests go only to the local
  model with no cloud fallback.

## 3. Operating profiles (`operating_profile.py`)

| Profile | Hosted inference | Cloud consent | Other providers |
| --- | --- | --- | --- |
| `hackathon` | Nebius Token Factory only | Per request; local request allowance | Blocked for hosted inference |
| `local` | None | Not applicable; cloud refused before any request | Blocked |
| `hybrid` (default) | Nebius Token Factory only | Per request; local chat default | Not used by this adapter |

`assert_hosted_inference` and `assert_hosted_url` enforce provider and host
rules. An unknown profile value fails closed.

## 4. Cloud controls (`nebius.py`, `nim.py`)

- Configuration fails closed: missing/invalid key, invalid model, invalid
  limits or invalid price strings raise `NebiusError`.
- Key is never printed in status output, reprs or logs (`field(repr=False)`).
- Request body keys are fixed: `model`, `messages`, `max_tokens`, `stream`,
  `n`, plus only opt-in `tools` / `tool_choice` / `response_format`.
- `max_tokens` default 2048, range 128–4096. Timeout bounded 5–300 s.
- Daily and monthly request limits (default 5 and 25; configurable with hard
  bounds) with atomic reservation. Corrupt budget files fail closed.
- No retries, no automatic redirects, no cloud fallback.
- Only the current prompt (and optional specialist guidance) is sent. No
  memory, history, files or tools.
- `model-usage.json` stores counts and estimated cost from user-configured
  prices. It never stores prompts or outputs. Cost is an estimate, never a
  billed amount.

## 5. Approvals and task execution

- `computer_use/permissions.py`: `PermissionBroker` with single-use approvals
  bound to `_scope_digest(tool, arguments, scope)` (canonical JSON + SHA-256),
  TTL 600 s, bounded store (max 256).
- `tasks.py` / `db.py`: approval digest binds platform, argv, cwd and task. A
  per-task OS lock prevents double execution. State changes are one SQLite
  transaction. Live owner checks distinguish a running hub from a crash.
- Emergency stop latch cancels a process group.
- Provider launch plans are argv lists; no shell interpolation.
- `providers.py`: OpenJarvis runs with a private, unique config per
  execution, created after workspace acquisition and bound to the plan.
  OpenJarvis tool-level restrictions are not OS sandboxing.
- `policy.py`: optional workflow policy validates complete step graphs before
  dispatch. Provider output never supplies permissions.

## 6. Filesystem and computer-use controls

- `computer_use/paths.py`: canonical resolution, protected system roots
  (`/etc`, `/usr`, `/bin`, `/boot`, `/proc`, `/sys`, `/dev`), credential paths
  (`~/.ssh`, `~/.gnupg`, browser credential databases) refused, symlink
  rejection, null-byte rejection, symlink-safe open through directory file
  descriptors where supported.
- Bounded reads (1 MiB default), bounded writes, bounded search, bounded
  archive/zip extraction, bounded process count (max 32 managed processes).
- `terminal.py`: clean environment, argv validation, process-group kill,
  bounded captured output.
- `browser.py`: Chrome DevTools control, only http/https, private and cloud
  metadata addresses blocked, robots check, redirect cap, download cap 5 MB,
  fetch timeout 15 s.
- `audit.py`: hash-chained audit log (`AuditLog.append/verify/events`).

## 7. Workspace and collaboration

- `workspace.py` acquires and locks a workspace before planning config.
- `multi_agent.py`: handoff contexts are byte-bounded (`bound_context`,
  `MAX_CONTEXT_BYTES`), plans validated (`validate_plan`), results
  synthesized from bounded step outputs.
- `artifacts.py`: dependency-scoped, expiring, content-digest and HMAC
  checked, current-user ownership, symlink-safe, 64 KiB limit; delivered to
  consumers as escaped JSON in an untrusted context block.
- `review.py`: reviews run in a Linux Bubblewrap/`prlimit` sandbox with
  generated-name-only staged copies; fixture review returns `inconclusive`
  only and does not take part in workflow completion. No compatible live
  reviewer adapter exists.

## 8. Storage security

- State directory and files are checked for ownership and private permissions
  (`db.py` `_check_private_dir`, `_check_private_file`, `_secure_sidecars`).
- SQLite WAL enabled, schema version checked, integrity verified, malformed
  records fail closed.
- Atomic JSON replacement with writer locks (`storage.py`).
- Task history stores metadata, not task text, argv, output or secrets.
- Logs and diagnostics redact secrets. Output shown in a terminal may still
  contain private data.

## 9. DO.IT (desktop app) controls

- Vault encryption for offline cache (AES-256-GCM; key via Electron
  `safeStorage` or system secret service), mode 0600.
- Memory sync uses the loopback API with the session token. Deletions use
  tombstones.
- Legacy profile migration is copy-only from an allow-list, skips symlinks,
  never overwrites, never deletes (`electron/userdata.js`).
- Electron app uses context isolation and a preload bridge; tests in
  `test/electron-security.test.mjs`, `test/security-adversarial.test.mjs`.

## 10. Known limits and open gaps

- Pattern-based secret detection and redaction is not full data-loss
  prevention.
- Cloud request limits count attempts, not money. Estimated cost is not a
  hard dollar cap; provider billing is outside our control.
- OpenJarvis and other external provider processes are not OS-sandboxed
  except for the fixture review path (Bubblewrap/`prlimit`).
- NVIDIA NIM and Nebius live cloud paths were verified against loopback
  fixtures only; no real key was present on this machine.
- SSRF and fetch blocks are heuristic checks, not a full network egress
  firewall.
- Local API relies on the bearer token and loopback binding. Any local
  process running as the same user can read process memory or the discovery
  file.
- DO.IT uses the system Chrome for browser automation in tests; test code is
  not part of the shipped security boundary.
