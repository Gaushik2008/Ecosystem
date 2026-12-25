# Verification Report — 2026-12-23

All checks ran on this machine (Linux 6.8, 8 CPU cores, 15,777 MB RAM, no
NVIDIA GPU, system Python 3.10, Node 22.23.5). No paid API call was made.

## 1. Ecosystem test suite

Command: `cd Projects/Ecosystem && timeout 280 python3 -m pytest -q`

Result: **747 passed, 10 skipped** (about 65 s).

- The 10 skipped tests are the opt-in Chromium/Playwright browser tests
  (`ECOSYSTEM_BROWSER_TEST`); no browser executable is installed.
- Focused runs during this pass:
  - `tests/test_nebius.py`: 51 passed.
  - `tests/test_local_ai.py`, `tests/test_usage.py`,
    `tests/test_operating_profile.py`, `tests/test_nebius_extended.py`:
    37 passed.
  - `tests/test_evaluation.py`: 6 passed.

## 2. Evaluation harness

Command: `jarvis-hub evaluate` (also run from the clean venv install).

Result: **2080/2080 passed**: memory 200, memory_operations 1080,
conversation 150, coding 150, provider_routing 100, multi_agent 100,
computer_use_security 150, background 100, desktop_voice 50.

Scope: synthetic offline behavioral checks. These are not 2,080 live
workflows and do not exercise inference, microphones or the desktop.

## 3. Python package build and clean install

Commands: `python3 -m pip wheel . --no-deps -w /tmp/eco-wheel`;
`python3 -m venv /tmp/eco-venv`; install wheel; run CLI.

Result:

- `jarvis-hub --version` -> `0.3.0`
- `jarvis-hub profile --json` -> valid JSON, default `hybrid`
- `jarvis-hub local status --json` -> `available: true`, `offline_ready: true`
- `jarvis-hub evaluate` -> `2080/2080 offline behavioral checks passed.`

## 4. Local AI live check (real Ollama)

Command: `dashboard_chat.stream_reply` with prompt "Reply with exactly: local
ready" against `http://127.0.0.1:11434`, model `qwen3.5:4b`, isolated state
directory `/tmp/eco-live-local`.

Result: reply `"local ready"` in 24.67 s; recorded usage 1 request, 50 prompt
tokens, 217 completion tokens, 0 cloud requests.

This verifies the local chat path end to end for one short prompt on CPU. It
is not a latency or throughput benchmark.

`jarvis-hub local status` on the real daemon: 8 cores, 15,777 MB RAM, no GPU,
installed `qwen3.5:4b`, loaded none at check time, recommendation
`qwen3.5:4b`.

## 5. Nebius Token Factory

Status: **live verification blocked** — `NEBIUS_API_KEY` is not set.
`jarvis-hub nebius status` reports `enabled: false`, `configured: false`,
`profile: hybrid`, `inference_verified: false`.

Verified only against loopback fixtures:

- Single request body keys `{model,messages,max_tokens,stream,n}` unchanged.
- Streaming SSE with usage, cancel, oversized output and tool-call rejection.
- Opt-in tools and `response_format` validation; unknown tool names rejected.
- Model discovery `GET /v1/models`; `--approve` required; no allowance used.
- Budget schema unchanged, atomic reservations, corrupt fails closed.
- Estimated cost from configured prices recorded in separate usage ledger.

## 6. DO.IT tests

Command (Node v22.23.5): `node --test "test/*.test.mjs"`.

Result: **173 top-level tests passed**, exit 0. This includes the EMO
20-state and 17-mood tests.

## 7. DO.IT Linux package

Commands: `./node_modules/.bin/electron-builder --linux AppImage deb`;
`node scripts/verify-linux-package.cjs`.

Artifacts:

- `dist/DO.IT-0.1.0.AppImage` (129,204,812 bytes)
- `dist/desktop-assistant_0.1.0_amd64.deb` (103,587,368 bytes)
- `dist/linux-unpacked/desktop-assistant`

Verifier output:

```
Packaged Electron 45.5.0; SQLite 3.54.1
PASS: packaged robot and icon, asar source integrity, native SQLite, AppImage header and Debian metadata.
```

The verifier checks packaged `src/web/emo.js`, `pet.js`, `index.html`,
`app.js`, icon bytes, native SQLite inside the packaged Electron,
AppImage ELF header and Debian control fields. It does not launch the GUI.

Note: `better-sqlite3` was missing from `node_modules` even though it is in
`package.json`; `npm install` restored it and changed one lockfile line
(`hasInstallScript: true`).

## 8. Not verified

- Live Nebius request, streaming, real token usage, real bill.
- Dashboard and pet UI screenshots or visual review in a browser/window.
- Playwright/Chromium tests, `scripts/e2e-pet.cjs`.
- Microphone, speakers, speech output.
- Idle CPU/RAM of the running pet.
- Git push, deployment or provisioning.
