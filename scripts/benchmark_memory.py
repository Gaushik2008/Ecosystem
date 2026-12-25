"""Reproducible memory retrieval benchmark: keyword-only vs hybrid semantic ranking.

Usage: python scripts/benchmark_memory.py [--json]
Runs in a throwaway JARVIS_HUB_HOME; needs the local Ollama embedding model
(JARVIS_HUB_EMBED_MODEL, default nomic-embed-text) for the hybrid column."""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "tests" / "data" / "memory_benchmark.json"


def run(embed=None) -> dict:
    from jarvis_hub import memory, memory_semantic
    data = json.loads(DATA.read_text())
    now = time.time()
    ids = {}
    conn = memory._connect()
    conn.close()
    for m in data["memories"]:
        entry = memory.save_memory(m["content"], dedup=False)
        ts = now - m["age_days"] * 86400
        conn = memory._connect()
        conn.execute("UPDATE memory_entries SET created_at=?, updated_at=? WHERE memory_id=?", (ts, ts, entry.memory_id))
        conn.commit()
        conn.close()
        ids[entry.memory_id] = m["id"]

    def score(rank_fn):
        hits1 = hits3 = 0
        rr = 0.0
        misses = []
        for q in data["queries"]:
            ranked = [ids[mid] for mid in rank_fn(q["q"])]
            pos = ranked.index(q["expect"]) + 1 if q["expect"] in ranked else None
            hits1 += pos == 1
            hits3 += bool(pos and pos <= 3)
            rr += 1 / pos if pos else 0
            if pos != 1:
                misses.append({"q": q["q"], "expect": q["expect"], "got": ranked[:3]})
        n = len(data["queries"])
        return {"recall@1": round(hits1 / n, 3), "recall@3": round(hits3 / n, 3), "mrr": round(rr / n, 3),
                "queries": n, "misses": misses}

    keyword = score(lambda q: [e.memory_id for e in memory.retrieve_memories(q, limit=10)])
    probe = memory_semantic.search("probe", embed=embed, min_score=0)
    hybrid = score(lambda q: [r["entry"].memory_id for r in memory_semantic.search(q, limit=10, embed=embed, min_score=0)["results"]]) \
        if probe["semantic"] else None
    return {"memories": len(data["memories"]), "model": probe["model"], "keyword": keyword, "hybrid": hybrid,
            "note": probe["note"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        os.environ["JARVIS_HUB_HOME"] = home
        report = run()
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for name in ("keyword", "hybrid"):
            row = report[name]
            print(f"{name:8} " + ("unavailable: " + report["note"] if row is None else
                                  f"recall@1 {row['recall@1']}  recall@3 {row['recall@3']}  MRR {row['mrr']}"))
    return 0 if report["hybrid"] is not None else 2


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    raise SystemExit(main())
