# Development Roadmap

## Current position (2026-12-23)

Branch `feature/hackathon-readiness` in Ecosystem and
`feature/doit-emo-integration` in DO.IT contain the merged checkpoint work
plus this pass. Nothing is pushed. Both suites pass; Linux packages and the
Python wheel are built locally.

## Completed this cycle

1. Baseline merge of newer checkpoint (`c0a6dbd`) with Nebius branch; DO.IT
   EMO branch merged with unified-memory work.
2. Supervisor env forwarding fix and provider isolation validation.
3. Nebius adapter extension: streaming, opt-in tools/JSON format, model roles,
   timeout, model discovery, usage ledger, cost estimates.
4. Operating profiles (`hackathon`, `local`, `hybrid`).
5. Local AI operations: hardware report, Ollama status, recommendation,
   warm-up, unload, context size, live local prompt verified.
6. Dashboard `nebius_stream` mode and `/v1/costs`, `/v1/profile`,
   `/v1/local/status`; `jarvis-hub costs`, `local`, `profile`.
7. Memory evaluation expanded to 1,080 distinct memory operation scenarios
   (2,080 total offline checks).
8. Docs set, `.env.example`, CHANGELOG, SECURITY, CONTRIBUTING.
9. Packaging: wheel validated in clean venv; DO.IT AppImage and deb built and
   verified with asar integrity and native SQLite check.

## Next steps (ordered)

| Priority | Item | Needs |
| --- | --- | --- |
| P0 | Live Nebius verification: `nebius connect --approve`, one `ask --stream`, record real usage and cost | Real `NEBIUS_API_KEY` and configured model ID |
| P0 | Visual check of dashboard (local chat, models view, consent flow, stream mode) | Desktop session / Chromium or Playwright browser |
| P1 | Visual check of DO.IT EMO pet states and `pet-mood` control; run `npm run e2e:pet` | Display; Playwright browser for web e2e |
| P1 | Physical voice check (mic input, spoken reply) | Microphone and speakers |
| P2 | Measure idle CPU/RAM of the packaged pet over a steady 60 s window | Working display run |
| P2 | Add dashboard cost/local status cards if judges need them on screen | UI work after visual review |
| P2 | Optional regional Nebius endpoint setting (`JARVIS_HUB_NEBIUS_BASE_URL`) with tests | Future requirement |
| P3 | Trim README and move long sections to docs index | Docs cleanup |
| P3 | CI workflow validation after GitHub Actions billing is restored | Repo admin access |

## Guardrails for future work

- Keep `hybrid` default; never enable Nebius implicitly.
- Keep the default `complete()` body keys unchanged; new fields are opt-in.
- Keep `nebius-budget.json` schema strict; put new counters in
  `model-usage.json`.
- Never execute model-returned tool calls.
- Never store prompts, outputs or keys in budget/usage ledgers.
- Do not claim live Nebius success without a real key and real response.
