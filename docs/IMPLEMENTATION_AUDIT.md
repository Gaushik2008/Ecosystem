# Implementation Audit — 2026-12-23

## Scope

Audit of the two working repositories on this machine:

| Repository | Branch | HEAD | Purpose |
| --- | --- | --- | --- |
| `Projects/Ecosystem` | `feature/hackathon-readiness` | `6434572` plus this work | Orchestration engine, dashboard, CLI, local AI, memory, Nebius adapter |
| `Projects/DesktopAssistant` | `feature/doit-emo-integration` | `7cf2238` | DO.IT Electron desktop pet with 20-state EMO robot and Ecosystem memory UI |

Baseline: checkpoint history bundle `c0a6dbd` merged with
`origin/feature/nebius-local-first`; DO.IT merged with
`origin/feature/doit-emo-robot` and the committed EMO robot work (`1de00c1`).
Newer work was never overwritten by older archive content.

## What was done in this pass

### Ecosystem

- **Nebius Token Factory adapter extension** (`src/jarvis_hub/nebius.py`):
  - Optional roles via `JARVIS_HUB_NEBIUS_FAST_MODEL` and
    `JARVIS_HUB_NEBIUS_REASONING_MODEL`; `nebius ask --role fast|reasoning`.
  - Configurable timeout (`JARVIS_HUB_NEBIUS_TIMEOUT`, 5–300 s).
  - Token/price inputs (`JARVIS_HUB_NEBIUS_INPUT_PRICE_PER_MILLION`,
    `JARVIS_HUB_NEBIUS_OUTPUT_PRICE_PER_MILLION`) for estimated cost only.
  - SSE streaming (`stream_complete`, `nebius ask --stream`, dashboard mode
    `nebius_stream`) with `stream_options.include_usage`, size/time bounds,
    cancel support, tool-call rejection and secret rejection.
  - Opt-in `tools` / `tool_choice` and `response_format`
    (`text`, `json_object`, `json_schema`). Tool calls are parsed, validated
    against the supplied definitions and **never executed**.
    The default request body stays exactly
    `{model, messages, max_tokens, stream, n}` (existing tests assert this).
  - Model discovery `GET /v1/models` (`nebius models --approve`,
    `nebius connect --approve`). No request allowance is consumed.
  - Usage and estimated cost recorded in `model-usage.json` via `usage.py`.
- **Operating profiles** (`src/jarvis_hub/operating_profile.py`): `hackathon`,
  `local` (default was avoided: default is `hybrid`), and `hybrid`.
  `local` refuses Nebius before any network call. `hackathon` allows only
  direct Nebius Token Factory hosts (loopback fixtures excepted).
  CLI: `jarvis-hub profile [--json]`.
- **Local AI operations** (`src/jarvis_hub/local_ai.py`): hardware detection
  (`/proc/cpuinfo`, `/proc/meminfo`, optional `nvidia-smi`, disk), Ollama
  status (`/api/tags`, `/api/ps`), recommendation preferring installed local
  models, warm-up and unload, configurable context
  (`JARVIS_HUB_LOCAL_CONTEXT`, 512–65536, default 8192), actionable errors.
  CLI: `jarvis-hub local status|warmup|unload [--json]`.
- **Usage and cost ledger** (`src/jarvis_hub/usage.py`): separate
  `model-usage.json` keeps the strict `nebius-budget.json` schema intact.
  Records counters for local and cloud only; corrupt files fail closed in
  `summary()` and never break inference. CLI: `jarvis-hub costs [--json]`.
  API: `GET /v1/costs`, `GET /v1/profile`, `GET /v1/local/status`.
- **Dashboard/Companion/DO.IT runner**: new `nebius_stream` mode in session
  validation, companion consent rule, DO.IT runner client, HTML mode option
  and `app.js` consent/stream wiring. Existing modes unchanged.
- **Local chat usage**: `dashboard_chat.stream_reply` passes `num_ctx` and
  records local usage when Ollama reports `done`.
- **Memory evaluation**: `src/jarvis_hub/memory_evaluation.py` adds 1,080
  deterministic read-only memory scenarios (disclosure policy, credential
  rejection/redaction, relevance scoring, policy-claim screening,
  normalization). Total evaluation is now 2,080 checks, all passing.
- **Earlier merge fixes retained**: supervisor forwards `OPENJARVIS_CONFIG`;
  provider isolation rejects cloud/invalid model names; CLI registers both
  `nim` and `nebius`.

### DO.IT

- EMO robot 20-state machine (committed earlier), id fix for duplicate HTML
  id, `pet-mood` control wiring, `verify-linux-package.cjs` checks
  `src/web/emo.js`.
- Linux packages built and verified on this machine:
  - `dist/DO.IT-0.1.0.AppImage` (about 123 MiB)
  - `dist/desktop-assistant_0.1.0_amd64.deb` (about 99 MiB)
  - `dist/linux-unpacked/desktop-assistant`
  - `scripts/verify-linux-package.cjs` output:
    `Packaged Electron 45.5.0; SQLite 3.54.1` and
    `PASS: packaged robot and icon, asar source integrity, native SQLite,
    AppImage header and Debian metadata.`
- `package-lock.json`: one line added (`hasInstallScript: true` for
  `better-sqlite3`) after `npm install` restored the missing dependency.
  This is a lock metadata correction, not a dependency change.

## Security invariants checked

- Cloud inference stays off by default (`JARVIS_HUB_NEBIUS_ENABLED=1`, key,
  model and per-request consent are all required).
- Cloud prompts never include saved memory or earlier turns; cloud turns do
  not trigger memory extraction.
- No retries, redirects or automatic cloud fallback.
- Keys never appear in status JSON, reprs or logs; prompts and outputs are
  never stored in the budget or usage ledgers.
- Plans from Nebius are validated and review-only (`executable: false`).
- Corrupt `nebius-budget.json` and `model-usage.json` fail closed.
- Streaming enforces line, stream size, output size, time and tool-call limits.
- Tool definitions are validated against OpenAI format; returned tool calls
  are validated against supplied names and never executed.
- Hackathon profile rejects non-Nebius hosted endpoints.

## Debt and gaps

- No real `NEBIUS_API_KEY` on this machine, so live inference, live
  streaming and real billing/cost figures are **not verified**. Only loopback
  protocol fixtures and official documentation were used.
- No Chromium/Playwright browser available; opt-in browser tests remain
  skipped. No fresh GUI screenshots were captured.
- Physical microphone and speakers were not tested.
- `docs/engineering/RELEASE_LEDGER.md` keeps historical entries; a new
  checkpoint section was appended for this pass.
- README remains long and partly overlaps with `docs/`.
