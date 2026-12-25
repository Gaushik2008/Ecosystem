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
| P8 Evaluation | 1000 synthetic behavioral probes | Implemented | Offline fixture verified | evaluation.py, test_evaluation.py | See current Git history | Independent live workflows and hardware acceptance | Provider/hardware access |
| P1 Providers | NVIDIA NIM adapter | Implemented | Verified against local fixtures | `jarvis-hub nim status/chat/acceptance`; `tests/test_nim.py` | See current Git history | Live inference, optional routing/streaming | API key for live |
| P0 Security | Foreground and supervised OpenJarvis config isolation | Implemented | Verified against real fixture processes | `tests/test_provider_isolation.py`; private config materialized at launch | See current Git history | OS sandbox, real OpenJarvis rerun | Provider installation |
| P1 Providers | FCC model alias/error handling | Not started | Not started | — | — | Fix aliases | Upstream 529 |
| P2 Voice | Physical mic/speech acceptance | Externally blocked | Externally blocked | — | — | Owner acceptance procedure | Physical hardware |
| P9 Release | Full pipeline with Node 22 + Chromium | Implemented | Implemented | Ecosystem 627 passed (ECOSYSTEM_BROWSER_TEST=1, Chromium 156); DO.IT 438 passed (Node v22.23.5) | 10539f5, 91e022a, 5cf93d5 | Final release checks after Sprint 2 | — |

## Checkpoint

- P4 unified memory is implemented, verified and committed in both repos (Ecosystem 10539f5, DO.IT 91e022a). Nothing pushed.
- Full suites with Node v22.23.5 and Chromium: Ecosystem 624 passed; DO.IT 438 passed.
- Real-app acceptance (isolated DBs, real Ecosystem dashboard + real Electron + local Ollama-compatible fixture): 12/12 passed; evidence in `docs/engineering/P4_acceptance_results.json`; script at `DesktopAssistant/scripts/p4-full-acceptance.mjs`.
- P3 is implemented, verified and committed in Ecosystem: black/charcoal/grey ChatGPT-like theme, 35 screenshots (5 sizes × 7 views) in `docs/engineering/screenshots/p3/`, review data in `docs/engineering/P3_ui_review.json` (0 px horizontal overflow), and `tests/test_dashboard_responsive.py` covers layout, phone controls, pager, deny, routing reset, model reset, audit trail and conversation delete.
- P3 fixes: connection status no longer wraps; phone layout keeps the composer in view with internal scrolling.
- Next in order: P5 is already verified (no open acceptance item); P6 blocks on a verified reviewer binary. The P1 standalone NVIDIA NIM adapter is now implemented and fixture-tested; live calls remain blocked until an API key exists. Next actionable work includes live acceptance or deeper P8 behavior checks.
- Known external blockers: live provider keys (P1), physical mic/speakers (P2), verified reviewer binary for P6.

## 2026-12-23 recovered checkpoint

- Development resumed from archived main `49046bd`, not the older remote main. Earlier Electron results and screenshots are retained historical evidence, not a fresh execution on this machine.
- Foreground and supervised OpenJarvis now use one private, unique configuration per execution, created after workspace acquisition. The approved config content and workspace are bound to the plan; planning does not create or overwrite temporary configuration. A normally terminated or cancelled run cleans its config; a forcibly killed process may leave a private temporary directory. OpenJarvis tool-level restrictions are not OS sandboxing.
- Optional Omega plans now carry the config fingerprint and are revalidated at execution, with a fixture test; real Omega inference remains unverified.
- NVIDIA NIM is explicitly opt-in and fixture-verified, not an implicit routing target. No live request or key was used.
- P8 evaluation no longer uses unconditional-success assertions or writes synthetic facts into the user memory store. Its 1,000 deterministic probes cover disclosure, classification, routing, DAG validation, path protection and approval binding; desktop/voice checks cover intent only. This is not a 1,000-live-workflow benchmark.
- The current environment cannot launch Chromium: its launcher exists but the browser executable is missing, and downloading the Playwright browser failed. The five opt-in browser tests were attempted and did not start a browser. Earlier owner-machine screenshot evidence remains historical only.

## 2026-12-23 hackathon readiness pass

| Area | Change | Status | Evidence | Notes |
| --- | --- | --- | --- | --- |
| Nebius | SSE streaming, opt-in tools/JSON format, roles, timeout, model discovery | Fixture-verified | tests/test_nebius_extended.py; 51 existing Nebius tests pass | Live inference blocked: no NEBIUS_API_KEY |
| Nebius | Separate usage/cost ledger `model-usage.json`, `costs` CLI, `/v1/costs` | Fixture-verified | tests/test_usage.py, tests/test_nebius_extended.py | Estimates only, not billed amounts; budget schema unchanged |
| Profiles | `hackathon` / `local` / `hybrid` operating profiles | Fixture-verified | tests/test_operating_profile.py | Default `hybrid`; local refuses cloud before any request |
| Local AI | Hardware/Ollama status, recommendation, warm-up, unload, context size | Verified (status + one live prompt) | `jarvis-hub local status`; live `qwen3.5:4b` reply "local ready" 24.67 s, 50/217 tokens | Not a benchmark |
| Dashboard | `nebius_stream` mode, `/v1/profile`, `/v1/local/status`, `/v1/costs` | Verified (API fixtures) | tests/test_nebius_extended.py | UI not re-screenshotted |
| Evaluation | 1,080 new memory operation scenarios; total 2,080 | Verified | `jarvis-hub evaluate` 2080/2080; tests/test_evaluation.py | Synthetic offline only |
| Packaging (Ecosystem) | Wheel 0.3.0 clean-venv install and CLI checks | Verified | /tmp/eco-venv run | Not published |
| DO.IT | Linux AppImage + deb built; asar/SQLite/header check | Verified | `scripts/verify-linux-package.cjs` PASS, Electron 45.5.0, SQLite 3.54.1 | GUI not launched |
| DO.IT | 173 Node tests (EMO states, moods, app) | Verified | Node v22.23.5 exit 0 | No browser e2e |
| Docs | Audit, matrix, roadmap, verification, readiness, Nebius, local, demo, judge Q&A, limitations, .env.example | Done | docs/ | — |

Known external blockers remain: real Nebius key for live cloud verification,
desktop/browser for visual review, physical microphone/speakers, and a real
idle CPU/RAM measurement.
