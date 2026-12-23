# Nebius Token Factory Integration

Direct integration with Nebius Token Factory (`https://api.tokenfactory.nebius.com/v1`,
OpenAI-compatible). No other hosted router is used for hosted inference.
Longer setup and privacy notes: [engineering/NEBIUS_TOKEN_FACTORY.md](engineering/NEBIUS_TOKEN_FACTORY.md).

## Default state

Off. Nebius requires all of:

1. `JARVIS_HUB_OPERATING_PROFILE` is `hybrid` (default) or `hackathon`; `local`
   refuses Nebius before any network request.
2. `JARVIS_HUB_NEBIUS_ENABLED=1`.
3. `NEBIUS_API_KEY` (valid printable key).
4. A model ID in `JARVIS_HUB_NEBIUS_MODEL` (never hardcoded, never guessed).
5. Explicit per-request consent: CLI `--approve`, dashboard checkbox, API
   `allow_cloud: true`, or Python `allow_cloud=True`.

See `.env.example` for all variables.

## Features

| Capability | CLI | Python | Dashboard |
| --- | --- | --- | --- |
| Local status, no network | `nebius status` | `nebius.status()` | Models view |
| Single request | `nebius ask TASK --approve [--json]` | `prepare` + `complete` | mode `nebius` |
| Streaming SSE | `nebius ask TASK --approve --stream` | `stream_complete(cfg, prompt, stop, emit)` | mode `nebius_stream` |
| Validated review-only plan | `nebius plan TASK --approve [--json]` | `prepare_plan` + `validated_plan` | mode `nebius_plan` |
| Fast / reasoning role | `nebius ask ... --role fast\|reasoning` | `cfg.fast_model` / `cfg.reasoning_model` | configured model |
| Model discovery | `nebius models --approve` | `discover_models(cfg)` | — |
| Connection check | `nebius connect --approve` | `discover_models(cfg)` | — |
| Help / role guidance | `--specialist ROLE` | `prepare(..., specialist=...)` | Specialist selector |
| Opt-in JSON / tools | Python only (`response_format`, `tools`, `tool_choice`) | validated, never executed | — |

Request body stays `{model, messages, max_tokens, stream, n}` unless the
caller opts in to streaming (`stream_options.include_usage`) or tools /
response format.

## Roles, limits and costs

| Variable | Default | Meaning |
| --- | --- | --- |
| `JARVIS_HUB_NEBIUS_MODEL` | required | Default model ID |
| `JARVIS_HUB_NEBIUS_FAST_MODEL` | unset | Model for `--role fast` |
| `JARVIS_HUB_NEBIUS_REASONING_MODEL` | unset | Model for `--role reasoning` |
| `JARVIS_HUB_NEBIUS_MAX_TOKENS` | `2048` | Output limit per request (128–4096) |
| `JARVIS_HUB_NEBIUS_TIMEOUT` | `120` | Total request/stream deadline in seconds (5–300) |
| `JARVIS_HUB_NEBIUS_DAILY_LIMIT` | `5` | Local attempt allowance per UTC day (0–1000) |
| `JARVIS_HUB_NEBIUS_MONTHLY_LIMIT` | `25` | Local attempt allowance per UTC month (0–10000) |
| `JARVIS_HUB_NEBIUS_INPUT_PRICE_PER_MILLION` | unset | Optional price for estimates |
| `JARVIS_HUB_NEBIUS_OUTPUT_PRICE_PER_MILLION` | unset | Optional price for estimates |

- `nebius-budget.json` keeps its strict four-key schema and counts reserved
  attempts atomically across processes. Failed or cancelled requests still
  count.
- `model-usage.json` (via `jarvis-hub costs [--json]`, `GET /v1/costs`)
  stores request/token counters and estimated cost. It never stores prompts,
  outputs, keys or request IDs. Cost is an estimate, never a billed amount.
- A reservation is not a dollar cap. Check account limits in Nebius.

## Privacy and safety

- Cloud prompts contain only the current prompt (plus optional specialist
  guidance). No saved memory, prior turns, files or tools are attached.
- Cloud turns do not trigger automatic memory extraction.
- Known credentials in a prompt cause refusal before reservation.
- One bounded HTTPS POST per request. No retries, redirects, fallback or
  automatic failover. Bounded response size and time.
- Streaming rejects tool calls, secret-bearing pieces, oversized lines,
  oversized output and timeouts; cancellation stops emission.
- Returned tool calls (when tools are supplied) are validated against
  supplied names and returned as data only; nothing is executed.
- Plans are validated by the existing planner and stay review-only
  (`executable: false`).

## Live verification status

**Not verified live on this machine: no `NEBIUS_API_KEY` is set.**
All protocol behavior is covered by loopback fixture tests
(`tests/test_nebius.py`, `tests/test_nebius_extended.py`). To verify live:

```bash
set -a; . ./.env; set +a
jarvis-hub nebius status
jarvis-hub nebius models --approve --json
jarvis-hub nebius connect --approve --json
jarvis-hub nebius ask "List three risks of an in-memory queue." --approve --stream
jarvis-hub costs --json
```
