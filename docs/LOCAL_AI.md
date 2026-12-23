# Local AI Guide (Ollama)

Ecosystem uses a loopback Ollama daemon as the default, private inference
path. No cloud key is needed.

## Commands

```bash
jarvis-hub local status [--json]   # hardware, daemon state, installed models, recommendation
jarvis-hub local warmup [--model NAME] [--json]   # load model with keep_alive 10m
jarvis-hub local unload [--model NAME] [--json]   # release model from memory
jarvis-hub costs [--json]          # today's local + cloud counters and estimated cost
```

`local status` exits 1 when Ollama is not reachable or the endpoint is not a
literal loopback address. Errors are actionable, e.g.
`Ollama is not reachable. Start it with: ollama serve` or
`No local model installed. Install with: ollama pull <model>`.

## What status reports

- Hardware: CPU cores and model from `/proc/cpuinfo`, memory from
  `/proc/meminfo`, GPU row from `nvidia-smi` if present, free disk on home.
- Endpoint: from OpenJarvis config `[engine.ollama] host`; only
  `http://127.0.0.1`, `http://localhost` or IPv6 loopback are accepted.
- Installed local models from `/api/tags`; `-cloud` / `:cloud` identifiers
  are listed separately as `cloud_only` and never recommended or accepted by
  local chat, warm-up or unload.
- Loaded models from `/api/ps`.
- Recommendation: prefers an installed model from a small safe list
  (`qwen3.5:4b` first when memory is sufficient); predicts `phi3:mini` on
  low-memory machines (under 6 GB).
- `offline_ready`: true when at least one local model is installed and the
  recommendation is installed.

## Context size

`JARVIS_HUB_LOCAL_CONTEXT` sets Ollama `options.num_ctx` for dashboard chat
and warm-up. Valid range 512–65536, default 8192. Invalid values are
rejected by `local_ai.context_size()` and dashboard chat falls back to 8192.

## Usage recording

When Ollama finishes a streamed chat (`done: true`), `dashboard_chat`
records `prompt_eval_count` and `eval_count` to `model-usage.json`.
`jarvis-hub costs` and `GET /v1/costs` show today's local requests, prompt
tokens and completion tokens. A corrupt ledger is reported by `costs` but
never breaks chat.

## Verified on this machine (2026-12-23)

- `local status`: available, offline_ready, endpoint `http://127.0.0.1:11434`,
  installed `qwen3.5:4b`, 8 cores, 15,777 MB RAM, no GPU.
- One live chat prompt ("Reply with exactly: local ready") returned
  `local ready` in 24.67 s on CPU and recorded 50 prompt / 217 completion
  tokens. Not a benchmark.

## API endpoints

- `GET /v1/models` — installed local models and selected model.
- `GET /v1/local/status` — same data as `jarvis-hub local status`.
- `GET /v1/costs` — usage summary plus Nebius status (local only, no network).
- `GET /v1/profile` — active operating profile.
