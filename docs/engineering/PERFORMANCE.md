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
