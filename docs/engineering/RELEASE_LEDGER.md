# Ecosystem release ledger

Status values: Not started, In progress, Implemented, Verified, Externally blocked.

| Milestone | Acceptance criterion | Implementation status | Verification status | Evidence | Commit SHA | Remaining work | External blocker |
|---|---|---|---|---|---|---|---|
| P4 Unified memory | Ecosystem authoritative memory API | Verified | Verified | memory.py, dashboard.py endpoints; tests/test_memory.py | ef7079a, f0c7018 | — | — |
| P4 Unified memory | DO.IT writes routed to Ecosystem API | Verified | Verified | electron/integrations/ecosystem/memorySync.js, main.js router | b244d71 | — | — |
| P4 Unified memory | Offline queue + sync after reconnect | Verified | Verified | test/memory-sync.test.mjs (8 tests) | b244d71 | — | — |
| P4 Unified memory | Idempotent migration, project preserved | Verified | Verified | test/memory-sync.test.mjs | b244d71 | — | — |
| P4 Unified memory | Deletion propagates, no resurrection | Verified | Verified | tombstones in memorySync.js + test | b244d71 | — | — |
| P4 Unified memory | Conflict detection and resolution | Verified | Verified | getMemory version check + test | ef7079a, b244d71 | — | — |
| P4 Unified memory | Conflict-resolution UI | Not started | Not started | — | — | Add controls in DO.IT UI | — |
| P4 Unified memory | Temporary conversations privacy | Not started | Not started | — | — | Session-scoped flag | — |
| P4 Unified memory | Opt-in auto extraction wired to chat | In progress | Not started | extract_memories API exists | e8e0536 | Wire to conversation lifecycle | — |
| P4 Unified memory | Protected offline cache encryption | In progress | Not started | queue protected 0600 | b244d71 | OS credential store key | — |
| P3 Jarvis UI/UX | Controls and responsive verification | In progress | Not started | dashboard_assets | c83b1de | Screenshots + control tests | — |
| P5 Computer-use security | Path/symlink/protection policies | Implemented | Verified | computer_use/paths.py, filesystem.py tests | 8ca0d2b | OS sandbox for providers | — |
| P6 Independent AI review | Real reviewer provider | Implemented | Not started | review.py, tests/test_review.py | — | Wire live provider | No verified review binary |
| P7 Background intelligence | Scheduler, recovery | Implemented | Verified | tests/test_scheduler.py, test_supervisor.py | — | Acceptance demos | — |
| P8 Evaluation | 1000 scenarios harness | Verified | Verified | evaluation.py, test_evaluation.py | 9174b3c | Deeper behavioral cases | — |
| P1 Providers | NVIDIA NIM adapter | Not started | Not started | — | — | Implement standalone adapter | API key for live |
| P1 Providers | FCC model alias/error handling | Not started | Not started | — | — | Fix aliases | Upstream 529 |
| P2 Voice | Physical mic/speech acceptance | Externally blocked | Externally blocked | — | — | Owner acceptance procedure | Physical hardware |
| P9 Release | Full pipeline with Node 22 + Chromium | In progress | Not started | baseline 618 tests | — | Run all, measure | — |
