# Memory Architecture

Date: 2026-12-24

## 1. Goals

- One personal memory store for the Ecosystem and the DO.IT desktop pet.
- Local only. Memory is never sent to a cloud model.
- Secrets are rejected or redacted before storage and before disclosure.
- Every change is attributable, bounded and deletable.

## 2. Ownership

| Layer | Owner | Location |
| --- | --- | --- |
| Authoritative store | Ecosystem `src/jarvis_hub/memory.py` | `<JARVIS_HUB_HOME>/memory.db` (SQLite) |
| API | `src/jarvis_hub/dashboard.py`, `local_api.py`, `dashboard_chat.py` | Loopback HTTP `/v1/...` |
| DO.IT local cache | `DesktopAssistant/electron/memory.js`, `integrations/ecosystem/memorySync.js` | `<userData>/memory/memories.sqlite` |
| Protected offline cache | `DesktopAssistant/electron/memoryVault.js` | `<userData>/vault` (AES-256-GCM) |
| Legacy profile folder | `DesktopAssistant/electron/userdata.js` | Copy-only migration from `Sir Pixel Desktop Assistant` (see §8) |

The Ecosystem store is authoritative when DO.IT syncs with the dashboard.
DO.IT keeps a local cache with an offline queue so memory still works when
the dashboard is not running.

## 3. Scheme

`memory_entries` table in `memory.db`:

| Field | Meaning |
| --- | --- |
| `memory_id` | Deterministic id derived from normalized content, scope and project |
| `scope` | `global` or `project` |
| `project` | Project name (required for `project` scope, absent for `global`) |
| `category` | Bounded category list in `memory.py` |
| `content` | Text, max 64 KiB (`_MAX_CONTENT_BYTES = 65536`) |
| `source` | `user`, `model` or `system` |
| `provenance` | Where the fact came from (for example chat turn, manual add) |
| `tags` | JSON list |
| `confidence` | 0..1 |
| `created_at`, `updated_at` | Unix timestamps |
| `expires_at` | Optional expiry |
| `version` | Incremented on correction; used for conflict checks |

Indexes: scope, project, category, source, created_at.
Limits: max 500 entries per scope (`_MAX_ENTRIES_PER_SCOPE`), page size 4 for
the UI list API (`PAGE_SIZE`), max 4096 characters sent in a chat context
block (`MAX_CHAT_CONTENT`).

## 4. Operations (`memory.py`)

| Function | Behavior |
| --- | --- |
| `save_memory` | Validates content length, rejects credentials and sensitive patterns, deduplicates by normalized key, assigns deterministic id, applies retention limit |
| `retrieve_memories` | Scoped search with relevance scoring (keyword/recency/confidence); enforces scope and project isolation; filters expired and sensitive rows |
| `recall_for_chat` | Returns a bounded text block plus ids for a chat turn; disclosure filter applied before text is built |
| `correct_memory` | Explicit update with version check; raises `MemoryConflictError` on version mismatch |
| `get_memory`, `list_page` | Single entry by id; paged list for the Memory view |
| `delete_memory`, `delete_project_memories`, `delete_expired` | Deletion by id/project/expiry |
| `export_memories`, `get_project_summary`, `get_context_for_task` | Export and task context helpers |
| `redact_secrets`, `_contains_sensitive` | Pattern-based redaction and rejection (API keys, bearer tokens, passwords, private keys, cloud credentials); see `_SENSITIVE_PATTERNS` |

`memory.py` stores only what the user wants kept. Temporary conversations do
not extract memory and are hidden from history. Auto-extraction is opt-in,
uses user text only, records provenance and project scope, and never extracts
from a turn that was itself a memory recall.

## 5. Sync with DO.IT

- DO.IT `memorySync.js` pushes local writes to the Ecosystem API and pulls
  changes. Writes made while offline stay in a queue and sync after reconnect.
- Conflict handling: `getMemory` version check; a 409 conflict opens the DO.IT
  conflict panel with saved/pending/merge choices.
- Deletions propagate with tombstones so deleted items are not re-created on
  the next sync.
- DO.IT projects stay separate from global memory. Migration of older DO.IT
  memory stores is idempotent and preserves the project field.
- The DO.IT offline cache is encrypted at rest (AES-256-GCM vault, key from
  Electron `safeStorage` or the system secret service; restricted mode is used
  when neither is available). Files are mode 0600.

## 6. Cloud boundary

- Cloud turns (Nebius, NIM) send only the current prompt and optional
  specialist guidance. No saved memory, earlier turns, files or tools.
- Cloud turns never trigger memory extraction.
- `memory.db` is never read by `nebius.py` or `nim.py`.
- DO.IT privacy routing classifies confidential requests and sends them only
  to the local model; no cloud fallback.

## 7. Verification and measurements

- Memory checks in the offline evaluation harness: 200 `memory` checks plus
  1,080 `memory_operations` checks (part of 2,080 total).
- `tests/test_memory.py`, `tests/test_memory_evaluation.py`,
  `tests/test_dashboard.py`, `tests/test_dashboard_responsive.py`.
- DO.IT memory test files: `memory-sync`, `memory-store-migration`,
  `memory-vault`, `memory-encryption`, `memory-deletion`, `memory-privacy`,
  `memory-project-isolation`, `memory-retrieval`, `memory-extraction`,
  `memory-conflict-ui`, `memory-consent`, `memory-storage`.
- Measured on this machine (Linux 6.8, 8 cores, 15,777 MB RAM, Python 3.10,
  isolated state): `retrieve_memories` over 200 entries averaged 2.16 ms;
  `recall_for_chat` averaged 5.54 ms (local micro-benchmark, not a CI gate).

## 8. Profile migration (DO.IT)

Earlier builds stored personal data under `~/.config/Sir Pixel Desktop Assistant`.
`electron/userdata.js` `migrateLegacyProfile()` copies only an allow-list:
`llm.json`, `memory.json`, `schedule.json`, `private-encrypted`, `memory`,
`vault`, `Local Storage`. Rules:

- Copy only. The legacy folder is never changed or deleted.
- Existing destination files are not overwritten.
- Symlinks are skipped.
- Copied files are set to mode 0600.
- The operation is idempotent and logs one summary line.

## 9. Known limits

- Pattern-based secret filtering is not full DLP. A secret written in an
  unusual format can be stored.
- Memory is single-user local state. There is no multi-user isolation model.
- Relevance scoring is keyword and recency based; there is no embedding index.
- Encrypted DO.IT cache protection depends on OS key storage. When none is
  available, restricted mode still applies file permissions but not encryption.
