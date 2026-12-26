# Performance (measured)

Measured 2026-12-25 on the owner's laptop (8 CPU threads, 15 GB RAM, no GPU, Python 3.10)
with `python scripts/perf_measure.py --idle-seconds 30`. Another local model was loaded
in Ollama at the time, so the CPU-bound figures (first semantic search, speech) vary
from run to run; ranges are from repeated runs.

| Measure | Result |
| --- | --- |
| CLI start (`jarvis-hub --version`, median of 5) | 250–310 ms |
| Dashboard start until the first API response | 340–380 ms |
| Dashboard idle CPU, 30 s window | **before 0.2 % → after 0.0–0.03 %** |
| Dashboard idle RAM (RSS) | 33 MB |
| `GET /v1/hq` latency, median of 20 | 3–4 ms |
| Keyword memory search (50 memories) | 2–4 ms |
| Hybrid memory search, first call (embeds 50 memories once) | 2.9–7.9 s |
| Hybrid memory search, warm (median) | 50–80 ms |
| Local speech recognition, 11 s clip (whisper.cpp base.en, 4 threads) | 1.9–4.4 s |
| whisper.cpp peak memory | 288 MB |
| Dashboard idle RAM / CPU after the `jarvis (11)` dashboard and voice work | 33.2 MB / 0.03 % (unchanged) |
| Local speech output, first call after start (Piper, Cori medium) | 2.5 s |
| Local speech output, short sentence (request to complete audio) | 1.9 s |
| Local speech output, 210 characters | 3.3 s |
| Piper peak memory (its own short-lived process) | 222 MB |
| Dashboard RAM after speaking | 34.5 MB |
| `GET /v1/hq` latency while speech is synthesised, median | 5.2 ms |
| Speech interruption (Escape to silence, browser test limit) | under 0.5 s |
| After the voice polish (2026-12-26): dashboard idle RAM / CPU | 32.6 MB / 0.03 % |
| After the voice polish: local speech, short sentence | 1.5–1.6 s |
| After the voice polish: local speech, 210 characters | 2.7 s |
| After the voice polish: a cached phrase | 6 ms |

## Local voices: Kokoro and Piper (2026-12-26)

Lenovo IdeaPad 3 15ITL6 (i5-1155G7, 4 cores / 8 threads, 16 GB, no GPU), `scripts/bench_voice.py`,
5 runs per text, median (worst). **Conditions matter:** during almost all of this work another
job kept Ollama at about 400 % CPU, so most rows are "while Ollama is generating". Only the idle
row was taken on a quiet machine, once, before the two memory and thread settings below.

| Measure | Kokoro 82M `af_heart` (ONNX, 4 threads) | Piper Cori |
| --- | --- | --- |
| Idle machine: short phrase, 1.6 s of audio | 0.99 s (0.99 s), 0.60× real time | not measured idle |
| Idle machine: 100 characters, 6.0 s of audio | 2.48 s (2.93 s), 0.42× real time | not measured idle |
| Idle machine: cold start to first audio | 3.4 s | not measured idle |
| Ollama busy: short phrase (29 characters) | 1.84 s (2.09 s), 1.12× | 1.55 s (2.23 s), 0.74× |
| Ollama busy: 100 characters | 5.59 s (6.09 s), 0.94× | 2.18 s (2.65 s), 0.44× |
| Ollama busy: 217 characters, 13 s of audio | 13.49 s (14.08 s), 1.03× | 3.37 s (3.40 s), 0.29× |
| Ollama busy: first request including model load | 7.3 s (9.6–10.8 s in other runs) | 1.5 s |
| CPU seconds per second of audio (Ollama busy) | 2.3–2.7 | not measured |
| Memory while loaded | about 715 MB, one process for all clients | 0 between utterances |
| Memory after 10 idle minutes | 0 (worker stopped) | 0 |
| Cached phrase | 1.7 ms (2.3 ms) | same cache |
| Stopping the worker (shutdown) | 70–145 ms | n/a |
| Dashboard request while speech is generated | 5.2 ms median, 17 ms worst (3.1 ms when quiet) | n/a |

Runtime choice, measured back to back while Ollama was busy: `kokoro-onnx` loaded in 6–12 s, used
about 880 MB at peak and installs in 780 MB; the official PyTorch runtime (`kokoro` 0.9.4, CPU
torch 2.14) loaded in 23–30 s, used about 1.5 GB and installs in 1.6 GB, and was no faster.
Kokoro-FastAPI was not installed: it wraps these same two runtimes in a web server and Docker
image, which JARVIS does not need because the dashboard already is the local speech API.

Settings that came out of measuring: 4 threads (2 and 8 were slower than real time); ONNX
Runtime's memory arena off (memory stays near 700 MB instead of growing past 1.1 GB on long
text, same speed); thread spinning off (same speed, about 35 % less CPU).

Read this as: on a quiet machine Kokoro is well ahead of real time and a short phrase starts in
about a second. While a model is generating on all four cores, Kokoro runs at about real time,
so there can be short gaps between sentences; Piper is lighter and stays ahead. Not measured:
the 8-bit and 16-bit models on an idle machine, and Ollama's tokens per second with and without
speech (Ollama was in use by another job throughout).

The idle CPU change came from the workflow runner. It polled every second; it now runs
when an action or finished step wakes it, and otherwise checks every 30 s, or every
second only while a workflow is active. Memory vectors are cached per content hash, so
only new or corrected memories are embedded. Speech runs one process at a time and
skips silent clips without starting whisper.

Speech figures are single runs from 2026-12-25 with another model loaded in Ollama; expect
variation. Audio is returned whole, so time to first audio equals the figures above; long
replies are sent in pieces of about 120 characters, so the first piece sets the wait.

Not measured: browser memory, ElevenLabs latency (no key), end-to-end voice response time
with a real person speaking, and agent execution time (it depends on the external agent).
