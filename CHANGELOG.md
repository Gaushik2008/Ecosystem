# Changelog

## 2026-12-23 — Hackathon readiness pass

### Added

- Operating profiles (`hackathon`, `local`, `hybrid`; default `hybrid`) with
  `jarvis-hub profile` and `/v1/profile`.
- Local AI operations: `jarvis-hub local status|warmup|unload`, hardware
  detection, Ollama discovery, model recommendation, context size
  (`JARVIS_HUB_LOCAL_CONTEXT`), `/v1/local/status`.
- Usage/cost ledger `model-usage.json` (`usage.py`), `jarvis-hub costs`,
  `/v1/costs`, estimated cloud cost from optional per-million prices.
- Nebius adapter extensions: SSE streaming (`stream_complete`,
  `ask --stream`, dashboard mode `nebius_stream`), fast/reasoning model roles
  (`--role`), configurable timeout, model discovery (`models --approve`),
  connection check (`connect --approve`), opt-in `tools` / `tool_choice` and
  `response_format`, token/cost recording.
- Memory evaluation module with 1,080 deterministic read-only memory
  operation scenarios; evaluation total is now 2,080 checks.
- Docs: implementation audit, feature matrix, roadmap, verification report,
  hackathon readiness, Nebius integration, local AI, demo script, judge Q&A,
  known limitations, `.env.example`, SECURITY, CONTRIBUTING.
- DO.IT Linux packages built and verified (AppImage, deb, linux-unpacked).

### Changed

- `dashboard_chat.stream_reply` passes `num_ctx` and records local usage.
- Companion and DO.IT runner consent validation includes `nebius_stream`.
- Dashboard adds the streamed Nebius mode and consent text.
- `supervisor.py` forwards `OPENJARVIS_CONFIG` to the supervisor child;
  provider isolation rejects cloud/invalid model names.
- README updated for new commands and evaluation count.

### Fixed

- Duplicate HTML id in DO.IT (`private-encrypt-details`).
- Removed unused `pet.css`; package verifier checks `src/web/emo.js`.
- Restored missing `better-sqlite3` install and added `hasInstallScript` to
  `package-lock.json` metadata.

### Not included

- Live Nebius inference (no API key on machine).
- Git push, deployment, paid cloud provisioning.
- Fresh GUI screenshots or browser test run.
