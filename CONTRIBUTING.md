# Contributing

## Setup

```bash
cd Ecosystem
python3 -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

DO.IT tests use Node 22+:

```bash
cd ../DesktopAssistant
node --test "test/*.test.mjs"
```

## Rules

- Keep cloud inference off by default and consent-gated.
- Do not hardcode model IDs or API keys.
- Do not log or store prompts, outputs or keys in budget/usage ledgers.
- Keep `nebius-budget.json` schema strict; add new counters to
  `model-usage.json`.
- Keep the default Nebius request body keys unchanged; new fields are opt-in.
- Never execute model-returned tool calls.
- Tests must not reach the external network; use loopback fixtures.
- Add or update tests for behavior changes.
- Do not claim live cloud verification without a real key and real response.

## Docs

Update the relevant file in `docs/` and the docs index in `README.md`.
