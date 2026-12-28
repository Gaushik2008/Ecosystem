"""Leaderboard from the result files: accuracy with a 95% interval, latency percentiles, failures.

  python3 benchmarks/intelligence/report.py            # prints a table, writes results/summary.csv and summary.json
Only what was actually run appears here; a missing row means that model was not run.
"""
import csv, json, math
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).parent / "results"


def wilson(k, n, z=1.96):
    if not n:
        return (0.0, 0.0)
    p, d = k / n, 1 + z * z / n
    mid, half = (p + z * z / (2 * n)) / d, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, mid - half), min(1.0, mid + half))


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else None


def main():
    summary, detail = [], {}
    for file in sorted(HERE.glob("*.jsonl")):
        rows = [json.loads(line) for line in file.read_text().splitlines() if line.strip()]
        if not rows:
            continue
        n, right = len(rows), sum(r["correct"] for r in rows)
        times = [r["total_s"] for r in rows if r.get("total_s") is not None]
        firsts = [r["first_s"] for r in rows if r.get("first_s") is not None]
        low, high = wilson(right, n)
        name = f"{rows[0]['provider']}:{rows[0]['model']} [{rows[0]['config']}]"
        row = {"model": name, "questions": n, "accuracy": round(right / n, 3), "ci95_low": round(low, 3), "ci95_high": round(high, 3),
               "first_token_p50_s": pct(firsts, 0.5), "p50_s": pct(times, 0.5), "p90_s": pct(times, 0.9), "p95_s": pct(times, 0.95), "p99_s": pct(times, 0.99),
               **{f"correct_within_{t}s": round(sum(1 for r in rows if r["correct"] and r.get("total_s", 1e9) <= t) / n, 3) for t in (5, 10, 20, 30)},
               "errors": sum(1 for r in rows if r.get("error")), "no_letter": sum(1 for r in rows if not r.get("error") and not r.get("picked")),
               "prompt_tokens": sum(r.get("prompt_tokens") or 0 for r in rows), "completion_tokens": sum(r.get("completion_tokens") or 0 for r in rows)}
        summary.append(row)
        groups = {}
        for field in ("subject", "difficulty", "type"):
            by = defaultdict(lambda: [0, 0])
            for r in rows:
                by[r[field]][0] += r["correct"]; by[r[field]][1] += 1
            groups[field] = {k: f"{a}/{b}" for k, (a, b) in sorted(by.items())}
        detail[name] = groups
    summary.sort(key=lambda r: -r["accuracy"])
    if not summary:
        print("No results yet."); return
    with (HERE / "summary.csv").open("w", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(summary[0])); writer.writeheader(); writer.writerows(summary)
    (HERE / "summary.json").write_text(json.dumps({"leaderboard": summary, "detail": detail}, indent=1))
    for r in summary:
        print(f"{r['model']}: {r['accuracy']:.0%} of {r['questions']} (95% {r['ci95_low']:.0%}-{r['ci95_high']:.0%}), p50 {r['p50_s']} s, p95 {r['p95_s']} s, "
              f"right within 5 s {r['correct_within_5s']:.0%}, errors {r['errors']}, no letter {r['no_letter']}")
        for field, groups in detail[r["model"]].items():
            print("   ", field + ":", ", ".join(f"{k} {v}" for k, v in groups.items()))


if __name__ == "__main__":
    main()
