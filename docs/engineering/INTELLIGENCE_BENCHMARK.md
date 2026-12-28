# JARVIS Universal Intelligence Benchmark

## What exists

- `benchmarks/intelligence/screening_v1.json`: the **screening set**, 100 original multiple-choice
  questions, 5 for each of 20 subjects; 30 easy, 40 medium, 20 hard, 10 expert. Frozen 2026-12-28.
- `benchmarks/intelligence/build_screening.py`: the source of that file. Every key was written by
  hand. For 49 questions the answer is also computed in the build (arithmetic, or the Python
  snippet is executed) and a mismatch with the key fails the build. The other 51 keys rest on the
  author's knowledge and have not been checked by a second person.
- `benchmarks/intelligence/run.py`: resumable runner, one JSON line per question. Local runs take
  the shared JARVIS inference slot. A cloud run needs the provider key **and** `--allow-cloud`,
  and stops cleanly after three rate-limit answers.
- `benchmarks/intelligence/report.py`: accuracy with a 95% Wilson interval, latency percentiles,
  failures, by subject, difficulty and type; writes `results/summary.csv` and `summary.json`.

The full 1,000-question benchmark, the held-out split and the consistency repeats are **not
written**. Nothing below is a result for them.

## Results so far

Only the local model has been run. No cloud model was run: the hub has no provider key, and cloud
runs need the owner's approval.

| Model | Configuration | Accuracy (95% interval) | Median | P95 | Right within 5 s | Errors |
|---|---|---|---|---|---|---|
| `qwen3.5:4b`, Ollama, this laptop | letter only | 65/100 (55%-74%) | 2.95 s | 5.09 s | 62% | 3 |
| `qwen3.5:4b`, Ollama, this laptop | three sentences of reasoning first, **first 67 questions only** | 60/67 (80%-95%) | 11.38 s | 24.12 s | 0% | 1 |

Measured while other work was using the laptop, so the times are upper bounds for this machine.
The three errors were requests that did not complete; they count as wrong.

By subject (out of 5): logic 5, networks 5, python 5, verbal 5; biology, c_cpp, dsa, java,
software engineering 4; AI/ML, chemistry, DBMS, OS, physics, probability, security, web 3;
mathematics 1; computer architecture 0; quantitative aptitude 0.

By type: concept 32/35, numerical 15/43, code output 6/10. Asked for a bare letter, the model
cannot work a calculation out, which is where it fails. Allowed three sentences of reasoning first
(`--config reason`), numerical questions went to 23/25 and computer architecture from 0/5 to 5/5,
at about four times the response time. That run was stopped at 67 of 100 questions when the laptop
ran out of memory; it covers 14 of the 20 subjects, so the two rows are not directly comparable.
Run the same command again to resume it.

## Against the targets

| Target | Local model, letter only |
|---|---|
| Accuracy at least 95% | 65% |
| Median complete answer under 5 s | 2.95 s |
| P95 under 10 s | 5.09 s |
| Reliability at least 99% | 97% (3 failed requests in 100) |

## Reproduce

    python3 benchmarks/intelligence/build_screening.py
    python3 benchmarks/intelligence/run.py --model qwen3.5:4b --config fast
    python3 benchmarks/intelligence/report.py
