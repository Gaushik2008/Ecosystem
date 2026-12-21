# Ecosystem release ledger

Status values: Not started, In progress, Implemented, Verified, Externally blocked.

| Milestone | Acceptance criterion | Implementation status | Verification status | Evidence | Commit SHA | Remaining work | External blocker |
|---|---|---|---|---|---|---|---|
| P4 Unified memory | Ecosystem authoritative memory API | Verified | Verified | memory.py, dashboard.py endpoints; tests/test_memory.py; tests/test_dashboard.py | ef7079a, 10539f5 | — | — |
| P4 Unified memory | DO.IT writes routed to Ecosystem API | Verified | Verified | electron/integrations/ecosystem/memorySync.js, main.js router; acceptance 1–4 | b244d71, 91e022a | — | — |
| P4 Unified memory | Offline queue + sync after reconnect | Verified | Verified | test/memory-sync.test.mjs; acceptance 5–6 | b244d71, 91e022a | — | — |
| P4 Unified memory | Idempotent migration, project preserved | Verified | Verified | test/memory-sync.test.mjs; test/memory-store-migration.test.mjs | b244d71, 91e022a | — | — |
| P4 Unified memory | Deletion propagates, no resurrection | Verified | Verified | tombstones in memorySync.js; acceptance 4 | b244d71, 91e022a | — | — |
| P4 Unified memory | Conflict detection and resolution | Verified | Verified | getMemory version check + resolve 409; test/memory-sync.test.mjs | ef7079a, b244d71, 91e022a | — | — |
| P4 Unified memory | Conflict-resolution UI | Verified | Verified | DO.IT conflict panel (saved/pending/merge controls); test/memory-conflict-ui.test.mjs; acceptance 7 | 10539f5, 91e022a | — | — |
| P4 Unified memory | Temporary conversations privacy | Verified | Verified | process-memory temp sessions, no extraction, hidden from history; test/memory-extraction.test.mjs; acceptance 9 | 10539f5, 91e022a | — | — |
| P4 Unified memory | Opt-in auto extraction wired to chat | Verified | Verified | extraction off by default, user text only, provenance, project scope; test/memory-extraction.test.mjs; acceptance 10–12 | 10539f5, 91e022a | — | — |
| P4 Unified memory | Protected offline cache encryption | Verified | Verified | AES-256-GCM vault, safeStorage/secret-tool key, restricted mode, 0600; test/memory-vault.test.mjs, test/memory-store-migration.test.mjs; acceptance 5, 8 | 91e022a | — | — |
| P4 Unified memory | Full Electron acceptance (12 workflows) | Verified | Verified | scripts/p4-full-acceptance.mjs; docs/engineering/P4_acceptance_results.json (12/12 pass) | 91e022a | — | — |
| P3 Jarvis UI/UX | Controls and responsive verification | Verified | Verified | black/charcoal/grey ChatGPT-like theme; 35 screenshots at 5 sizes × 7 views; P3_ui_review.json (0 px overflow); tests/test_dashboard_responsive.py (3 tests) | c83b1de, 5cf93d5 | — | — |
| P5 Computer-use security | Path/symlink/protection policies | Implemented | Verified | computer_use/paths.py, filesystem.py tests | 8ca0d2b | OS sandbox for providers | — |
| P6 Independent AI review | Real reviewer provider | Implemented | Not started | review.py, tests/test_review.py | — | Wire live provider | No verified review binary |
| P7 Background intelligence | Scheduler, recovery | Implemented | Verified | tests/test_scheduler.py, test_supervisor.py | — | Acceptance demos | — |
| P8 Evaluation | 1,000 synthetic offline contract cases | Verified | Verified | evaluation.py, test_evaluation.py, `jarvis-hub evaluate` (1,000/1,000) | consolidation | Live provider and hardware evaluations are separate | — |
| P1 Providers | NVIDIA NIM adapter | Not started | Not started | — | — | Implement standalone adapter | API key for live |
| P1 Providers | FCC model alias/error handling | Not started | Not started | — | — | Fix aliases | Upstream 529 |
| P2 Voice | Physical mic/speech acceptance | Externally blocked | Externally blocked | — | — | Owner acceptance procedure | Physical hardware |
| P9 Release | Full pipeline with Node 22 + Chromium | Implemented | Implemented | Ecosystem 627 passed (ECOSYSTEM_BROWSER_TEST=1, Chromium 156); DO.IT 438 passed (Node v22.23.5) | 10539f5, 91e022a, 5cf93d5 | Final release checks after Sprint 2 | — |

## Checkpoint

- P4 unified memory is implemented, verified and committed in both repos (Ecosystem 10539f5, DO.IT 91e022a). Nothing pushed.
- Full suites with Node v22.23.5 and Chromium: Ecosystem 624 passed; DO.IT 438 passed.
- Real-app acceptance (isolated DBs, real Ecosystem dashboard + real Electron + local Ollama-compatible fixture): 12/12 passed; evidence in `docs/engineering/P4_acceptance_results.json`; script at `DesktopAssistant/scripts/p4-full-acceptance.mjs`.
- P3 is implemented, verified and committed in Ecosystem: black/charcoal/grey ChatGPT-like theme, 35 screenshots (5 sizes × 7 views) in the owner’s uploaded archive (not republished), review data in `docs/engineering/P3_ui_review.json` (0 px horizontal overflow), and `tests/test_dashboard_responsive.py` covers layout, phone controls, pager, deny, routing reset, model reset, audit trail and conversation delete.
- P3 fixes: connection status no longer wraps; phone layout keeps the composer in view with internal scrolling.
- Next in order: P5 is already verified (no open acceptance item); P6 blocks on a verified reviewer binary. Next actionable item is P1 NVIDIA NIM standalone adapter (unit-tested with a fake upstream; live call stays externally blocked until an API key exists).
- Known external blockers: live provider keys (P1), physical mic/speakers (P2), verified reviewer binary for P6.

## Consolidated Nebius feature update (21 December 2026)

See [current consolidation evidence](NEBIUS_CONSOLIDATION_2026-12-21.md).
The 14-commit owner-local Ecosystem source snapshot was reconciled with the
Nebius branch. The latest managed-host run passed 672 Python checks (including 7 Chromium
checks), 12 Node checks and the wheel installation checks; 23 platform-dependent
Python checks still require an appropriate host. No live paid inference or
physical-device test was performed in this run. Historical DesktopAssistant
acceptance evidence does not mean the latest companion code was republished.
