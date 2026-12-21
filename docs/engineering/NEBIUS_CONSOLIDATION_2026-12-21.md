# Nebius + local-first consolidation — 2026-12-21

## Source provenance

This update consolidates GitHub's Nebius feature branch
(`d05bcd654657288f95e827296ed1b48adb93d228`) with the owner's uploaded
Ecosystem archive (local main `49046bd9a9bc168ad02023fa2587b2c502b549e4`).
Their common ancestor was `2a03416577a014e8dadc2b41203f06630caaccbb`.
The reviewed source snapshot is preserved; the private archive's 35 UI
screenshots, virtual environment, build artifacts, and Git metadata are not
republished. The archive's prior acceptance summaries are historical evidence,
not newly repeated physical-device tests.

## Implemented

- Local Ollama chat remains the default, without a Nebius account or paid call.
- Explicit Nebius reasoning and validated review-only plans retain the existing
  per-turn consent, attempt budget, completion limit, and no-auto-fallback policy.
- Local memory extraction is opt-in, scoped, and skips Nebius, temporary,
  failed and cancelled turns. Project changes inhibit extraction.
- Temporary sessions have an explicit discard control and cannot recall
  memory or produce persistent task/operation records.
- OpenJarvis isolated TOML is serialized safely, fingerprinted with the plan,
  and materialized only at execution in a private, exclusive temporary file.
  Both foreground and background adapters use this environment.
- Uploaded responsive dashboard, multi-agent execution, and filesystem race-safety changes are consolidated.
- Replaced evaluation placeholders with 1,000 generated offline software contract checks. No memory database writes, real provider calls, computer commands, or physical voice tests. Fixed JWT/private-key credential detection and inference disclosure filtering.

## Verification on the managed test host

| Check | Result |
| --- | --- |
| Full Python suite with Chromium enabled | 672 passed, 23 skipped (includes all 7 browser checks) |
| Offline synthetic contract evaluation | 1,000/1,000 passed |
| Node Freebuff/DO.IT protocol tests | 12 passed |
| Wheel 0.3.0 build and isolated installation smoke tests | Passed |
| Whitespace and JavaScript syntax checks | Passed |

The 23 Python skips need Unix-domain sockets or a root-owned Python and supported
Bubblewrap user/network namespaces. The wheel's Unix socket supervisor smoke
check also could not run on this host.

Nebius integration tests use a deterministic loopback protocol fixture.
No actual paid call was sent and no account key was requested or stored.
The owner must verify a real configured Token Factory model before claiming
live inference, and run sandbox, background supervisor, physical microphone/
speaker and latest DesktopAssistant acceptance on the appropriate platform.
NVIDIA NIM and FCC live account work remain separate release-ledger items.

## Offline evaluation

Run `jarvis-hub evaluate` for an aggregate summary or
`jarvis-hub evaluate --json` for per-case input, expected contract and results.

All 1,000 generated cases passed: 200 memory privacy, 150 conversation
classification, 150 coding plan checks, 100 provider routing/consent, 100
multi-agent dependencies, 150 computer-use path policies, 100 scheduler
dependency/failure checks with fixture callbacks, and 50 desktop intent parser
checks. These are parameterized deterministic contracts, **not** 1,000 unique
end-user tasks, inference accuracy measurements, or voice hardware tests.
The preceding owner archive had unconditional and weak assertions in its
evaluation; those are replaced and the test suite now requires all cases to pass.
