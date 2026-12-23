# Feature Matrix — 2026-12-23

Status values: **Verified** (ran on this machine), **Fixture-verified**
(loopback/synthetic test only), **Implemented** (code exists, not executed
here), **Blocked** (missing external input), **Not built**.

| Area | Feature | Where | Status | Evidence / limits |
| --- | --- | --- | --- | --- |
| Local inference | Tool-free Ollama chat in dashboard | Ecosystem `dashboard_chat.py` | Verified | Live `qwen3.5:4b` reply "local ready" in 24.67 s; usage 50 in / 217 out tokens recorded |
| Local inference | Hardware detection and model recommendation | `local_ai.py` | Verified | `jarvis-hub local status --json`: 8 cores, 15,777 MB RAM, no GPU, `qwen3.5:4b` recommended |
| Local inference | Warm-up and unload | `local_ai.py` | Fixture-verified | Loopback fake Ollama asserts `keep_alive` 10m / 0 and `num_ctx` |
| Local inference | Configurable context `JARVIS_HUB_LOCAL_CONTEXT` | `local_ai.py`, `dashboard_chat.py` | Fixture-verified | Validation tests 512–65536 |
| Local inference | Live chat with real model | Ecosystem | Verified | One prompt only; not a benchmark |
| Hosted inference | Nebius status, budget, consent, complete | `nebius.py` | Fixture-verified | 51 tests in `tests/test_nebius.py`; off by default |
| Hosted inference | Nebius SSE streaming | `nebius.py`, dashboard `nebius_stream` | Fixture-verified | Loopback SSE fixture; live streaming Blocked (no key) |
| Hosted inference | Tools / JSON response format (opt-in) | `nebius.py` | Fixture-verified | Tool calls validated, never executed |
| Hosted inference | Model discovery and connect check | `nebius.py` | Fixture-verified | `GET /v1/models` fixture; requires `--approve` |
| Hosted inference | Fast/reasoning model roles, timeout | `nebius.py` | Fixture-verified | Role flag selects configured model |
| Hosted inference | Live Token Factory request | Nebius API | Blocked | `NEBIUS_API_KEY` is not set; status shows disabled, `inference_verified: false` |
| Routing | Operating profiles hackathon/local/hybrid | `operating_profile.py` | Fixture-verified | Default `hybrid`; local blocks Nebius; hackathon blocks non-Nebius hosts |
| Routing | Provider recommendation, feedback, history | `router.py`, `feedback.py` | Verified | 100 routing checks; 747 Ecosystem tests passed |
| Memory | Unified memory API (save/retrieve/correct/delete/export/extract/conflict) | `memory.py` | Verified | `tests/test_memory.py`, dashboard endpoints |
| Memory | Disclosure policy, credential rejection, redaction | `memory.py` | Verified | 200 disclosure probes + 1,080 new memory operation checks, all pass |
| Memory | Console memory UI (search, page, delete, extraction toggle) | Ecosystem dashboard, DO.IT | Verified (API/tests) | Browser UI not re-screenshotted |
| Evaluation | Offline behavioral harness | `evaluation.py` | Verified | 2,080/2,080 passed; synthetic offline only |
| Usage/cost | Token and estimated cost ledger, `/v1/costs`, `jarvis-hub costs` | `usage.py` | Fixture-verified | Corrupt file fails closed; estimates are not billed amounts |
| Tasks | Approval-bound foreground tasks, cancellation, artifact check | `local_api.py`, `cli.py` | Verified | Existing suite 747 passed |
| Tasks | Background supervisor with forwarded config | `supervisor.py` | Verified | `test_background_dashboard_real_supervisor` passes after env fix |
| Desktop pet | DO.IT EMO 20-state robot and 17 moods | DO.IT `src/web/emo.js` | Verified (unit) | 173 Node tests passed; built package includes `emo.js` |
| Desktop pet | Linux AppImage and deb | DO.IT `dist/` | Verified | `verify-linux-package.cjs` PASS, Electron 45.5.0, SQLite 3.54.1 |
| Desktop pet | Visual appearance and animations | DO.IT window | Not checked visually | No GUI screenshot or browser run in this pass |
| Voice | Speech intent classification | `router.py` | Fixture-verified | 50 desktop/voice intent checks; physical mic/speaker Blocked |
| Computer use | Protected-path policy and approval flows | `computer_use/` | Fixture-verified | 150 security checks; no physical GUI automation run |
| Packaging | Ecosystem wheel `jarvis_hub-0.3.0` | Ecosystem | Verified | Built and installed in clean venv; `jarvis-hub --version` 0.3.0, profile, local status and evaluate work |
| Security | Secret filtering, redaction, local state permissions | `memory.py`, `storage.py`, `conftest.py` | Verified | Tests including corrupt state and loopback-only network |
| Docs | Audit, matrix, roadmap, verification, readiness, Nebius, local, demo, judge Q&A | `docs/` | Done | See links in README |
| Hosting/publishing | Git push, public deploy, paid cloud resources | — | Not done | Intentionally not requested or authorized |
