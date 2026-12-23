# Hackathon Readiness — 2026-12-23

## Verdict

**Ready for a local-first hackathon demo with an honest live-cloud caveat.**

- The local path works on this machine: Ollama `qwen3.5:4b` answered a real
  prompt through the product code; dashboard, CLI, memory, approvals,
  evaluation and the DO.IT EMO desktop pet are implemented and tested.
- The Nebius Token Factory integration is built and fixture-verified:
  consent-gated, bounded, budgeted, streaming, model discovery, optional
  tools/JSON format, estimated cost ledger. **Live Nebius inference is not
  verified because no API key is set on this machine.** A demo that shows
  Nebius must first configure a real key and model and run
  `jarvis-hub nebius connect --approve` and one `ask --approve`.

## Readiness scores (judge-oriented, 1–10)

| Dimension | Score | Reason |
| --- | --- | --- |
| Local-first AI | 9 | Real Ollama chat, hardware detection, warm-up/unload, context config, live reply |
| Nebius integration design | 9 | Direct Token Factory only, explicit consent, budgets, streaming, discovery, cost estimates |
| Nebius live proof | 2 | No key on machine; only loopback protocol fixtures |
| Orchestration and approvals | 8 | Existing 747-test suite, approval binding, foreground/background tasks, provider isolation |
| Memory and privacy | 9 | Unified memory API, disclosure filter, credential rejection, 1,280 memory checks |
| Evaluation harness | 8 | 2,080 deterministic offline checks; synthetic, not live workflows |
| Desktop pet (DO.IT) | 8 | 20-state EMO robot, 173 Node tests, verified AppImage and deb; not viewed on screen this pass |
| Documentation | 8 | Audit, matrix, roadmap, verification, readiness, Nebius, local, demo script, judge Q&A |
| Security posture | 8 | No cloud default, no retries, no tool execution, corrupt state fails closed, loopback tests |
| Packaging | 9 | Wheel clean-install verified; AppImage/deb built and verified |
| Demo polish | 6 | No fresh screenshots; browser tests skipped; no physical voice check |

## What a judge can see today (no key needed)

1. `jarvis-hub profile` and `jarvis-hub local status` — profiles and real
   hardware/Ollama state.
2. `jarvis-hub evaluate` — 2,080/2,080 offline checks.
3. Local chat in the dashboard with memory recall and memory management.
4. DO.IT EMO pet states and the packaged Linux app.
5. `jarvis-hub nebius status` — disabled by default and consent explanation.
6. Fixture tests: `python3 -m pytest -q tests/test_nebius.py tests/test_nebius_extended.py`.

## What needs a key (Nebius demo path)

```bash
export JARVIS_HUB_OPERATING_PROFILE=hackathon   # or hybrid
export JARVIS_HUB_NEBIUS_ENABLED=1
export NEBIUS_API_KEY=...                       # never commit or screen-share
export JARVIS_HUB_NEBIUS_MODEL=<model id from your account>
jarvis-hub nebius status
jarvis-hub nebius models --approve
jarvis-hub nebius connect --approve
jarvis-hub nebius ask "Summarize the top risks in this design: ..." --approve --stream
```

Until those commands run against a real account and return a real model
response, say "Nebius integration is fixture-tested; live inference is
pending a key." Do not show a fabricated cloud answer.

## Costs

- Local path: no API cost. One live 4B prompt took 24.67 s on CPU.
- Cloud path (when enabled): price per million tokens must be set via
  `JARVIS_HUB_NEBIUS_INPUT_PRICE_PER_MILLION` and
  `JARVIS_HUB_NEBIUS_OUTPUT_PRICE_PER_MILLION`; `jarvis-hub costs` then shows
  **estimated** cost, never billed cost. Local request limits count attempts,
  not dollars.
- No paid cloud resources were created. No deployment or hosting was done.

## Top remaining actions

1. Add a real `NEBIUS_API_KEY` and model ID, run connect + one streamed ask,
   and capture the reported usage JSON.
2. Capture fresh dashboard and DO.IT screenshots on a desktop session.
3. Run the physical microphone/speaker check and the opt-in browser tests.
4. Measure pet idle CPU/RAM for the benchmark section.
