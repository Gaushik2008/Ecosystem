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

The idle CPU change came from the workflow runner. It polled every second; it now runs
when an action or finished step wakes it, and otherwise checks every 30 s, or every
second only while a workflow is active. Memory vectors are cached per content hash, so
only new or corrected memories are embedded. Speech runs one process at a time and
skips silent clips without starting whisper.

Not measured: end-to-end voice response time with a real person speaking, and agent
execution time (it depends on the external agent).
