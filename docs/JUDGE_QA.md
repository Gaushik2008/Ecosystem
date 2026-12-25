# Judge Q&A

**Is hosted inference really using Nebius Token Factory?**
Yes in code: the adapter calls
`https://api.tokenfactory.nebius.com/v1/chat/completions` and `/v1/models`
directly with a Bearer key, OpenAI-compatible format. Live proof is pending
a real key on this machine; tests use loopback fixtures.

**Can I see a live cloud answer right now?**
Only after setting `NEBIUS_API_KEY`, `JARVIS_HUB_NEBIUS_MODEL`,
`JARVIS_HUB_NEBIUS_ENABLED=1` and running `jarvis-hub nebius connect
--approve` plus one `jarvis-hub nebius ask ... --approve --stream`. Without
those, the honest answer is "fixture-verified, live pending".

**What stops accidental cloud spending?**
Off by default; explicit enable flag, key and model; per-request consent;
local daily/monthly attempt limits with atomic reservations; bounded output
tokens and time; one request with no retries or redirects; separate budget
and usage ledgers. The local allowance counts attempts, not dollars.

**Does cloud reasoning see my memories or files?**
No. Cloud turns send only the current prompt (and optional specialist
guidance). No saved memory, earlier turns, files or tools. Cloud turns never
trigger memory extraction.

**Is the cost number real?**
No. `cloud_estimated_cost` is an estimate from prices you configure. It is
labeled `cloud_cost_estimated` and the report states it is never a billed
amount.

**What is the hackathon operating profile?**
`hackathon` allows only direct Nebius Token Factory hosts for hosted
inference and blocks unrelated providers/endpoints. `local` disables cloud
entirely before any request. `hybrid` (default) is local first with
consent-gated Nebius. Switch with `JARVIS_HUB_OPERATING_PROFILE`.

**Does the model execute tools?**
No. Tools/response_format are opt-in Python parameters; returned tool calls
are validated against supplied function names and returned as data. Nothing
is executed. Plans are validated and review-only.

**What does the evaluation prove?**
2,080 deterministic offline behavioral checks covering memory disclosure and
operations, classification, routing, DAG validation, protected paths,
approval binding, background state, and voice/desktop intent. It is not a
live model or hardware benchmark.

**What is verified on real hardware?**
Ecosystem pytest (747 passed, 10 skipped browser tests), a real Ollama
`qwen3.5:4b` reply through the product code (24.67 s, tokens recorded),
wheel build and clean-venv install, DO.IT Node tests (173) and Linux
AppImage/deb build with asar/SQLite/header check. No microphone, speakers,
GPU or visual UI check in this pass.

**Why were 10 tests skipped?**
They require a Playwright Chromium browser, which is not installed here.
Skip does not mean pass.

**What are the biggest limitations?**
See [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md): no live Nebius proof, no
fresh GUI screenshots, no physical voice check, no idle CPU/RAM benchmark,
synthetic evaluation, and local allowance is not a hard dollar cap.
