"""Memory benchmark v2: dev/held-out splits, temporal and superseded memories, project
isolation, deleted/expired/sensitive leakage and abstention on unanswerable questions.

Usage: python scripts/benchmark_memory_v2.py [--split dev|heldout] [--json]
Needs the local Ollama embedding model for the hybrid column (keyword runs regardless)."""
import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path

DATA = Path(__file__).resolve().parent.parent / "tests" / "data" / "memory_benchmark_v2.json"


def load(memory):
    data = json.loads(DATA.read_text())
    now = time.time()
    ids, hidden, project_of, rejected = {}, set(), {}, []
    for m in data["memories"]:
        if m.get("sensitive"):
            try:
                memory.save_memory(m["content"], dedup=False)
                rejected.append((m["id"], False))
            except ValueError:
                rejected.append((m["id"], True))
            continue
        kw = {"scope": m.get("scope", "global"), "project": m.get("project"), "dedup": False}
        if m.get("expired"):
            kw["expires_at"] = now - 3600
        entry = memory.save_memory(m["content"], **kw)
        ts = now - m["age_days"] * 86400
        conn = memory._connect()
        conn.execute("UPDATE memory_entries SET created_at=?, updated_at=? WHERE memory_id=?", (ts, ts, entry.memory_id))
        conn.commit()
        conn.close()
        ids[entry.memory_id] = m["id"]
        if m.get("project"):
            project_of[m["id"]] = m["project"]
        if m.get("deleted"):
            memory.delete_memory(entry.memory_id)
            hidden.add(m["id"])
        if m.get("expired"):
            hidden.add(m["id"])
    by_name = {v: k for k, v in ids.items()}
    for m in data["memories"]:
        if m.get("supersedes"):
            memory.supersede_memory(by_name[m["supersedes"]], by_name[m["id"]])
    return data, ids, hidden, project_of, rejected


def evaluate(split: str, embed=None, loaded=None) -> dict:
    from jarvis_hub import memory, memory_semantic as ms
    data, ids, hidden, project_of, rejected = loaded or load(memory)
    queries = data[split]

    def hybrid(q, project):
        found = ms.search(q, scope="global", limit=10, embed=embed, min_score=0)
        rows = found["results"]
        if project:
            rows = rows + ms.search(q, scope="project", project=project, limit=10, embed=embed, min_score=0)["results"]
            rows.sort(key=lambda r: r["score"], reverse=True)
            # time ordering across the merged lists, as recall does
            intent = ms.temporal_intent(q)
            if intent:
                rows = ms._apply_time(rows, intent, {}, False)
        return [(ids[r["entry"].memory_id], r["score"]) for r in rows], found["semantic"]

    def keyword(q, project):
        rows = memory.retrieve_memories(q, scope="global", limit=10)
        if project:
            rows += memory.retrieve_memories(q, scope="project", project=project, limit=10)
        return [(ids[e.memory_id], 1.0) for e in rows], True

    out = {}
    for name, fn in (("keyword", keyword), ("hybrid", hybrid)):
        hits1 = hits3 = 0
        rr = 0.0
        answerable = abstained = unanswerable = leaks = 0
        misses, scores_unans, scores_top = [], [], []
        semantic = True
        for q in queries:
            ranked, semantic = fn(q["q"], q.get("project"))
            names = [n for n, _ in ranked]
            for n in names:
                if n in hidden or (n in project_of and project_of[n] != q.get("project")):
                    leaks += 1
            if q["expect"] is None:
                unanswerable += 1
                top = ranked[0][1] if ranked else 0.0
                scores_unans.append(round(top, 3))
                if name == "keyword":
                    abstained += not ranked
                else:
                    abstained += top < ms.ABSTAIN_SCORE
                continue
            answerable += 1
            pos = names.index(q["expect"]) + 1 if q["expect"] in names else None
            if pos == 1 and ranked:
                scores_top.append(round(ranked[0][1], 3))
            hits1 += pos == 1
            hits3 += bool(pos and pos <= 3)
            rr += 1 / pos if pos else 0
            if pos != 1:
                misses.append({"q": q["q"], "kind": q["kind"], "expect": q["expect"], "got": names[:3]})
        if name == "hybrid" and not semantic:
            out[name] = None
            continue
        out[name] = {"recall@1": round(hits1 / answerable, 3), "recall@3": round(hits3 / answerable, 3),
                     "mrr": round(rr / answerable, 3), "answerable": answerable,
                     "abstain_accuracy": round(abstained / unanswerable, 3), "unanswerable": unanswerable,
                     "leaks": leaks, "misses": misses,
                     "unanswerable_top_scores": scores_unans, "correct_top_scores_min": min(scores_top, default=None)}
    out.update(split=split, queries=len(queries), sensitive_rejected=all(ok for _, ok in rejected),
               abstain_threshold=ms.ABSTAIN_SCORE)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--split", choices=("dev", "heldout"), default="heldout")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as home:
        os.chmod(home, 0o700)
        os.environ["JARVIS_HUB_HOME"] = home
        os.environ.pop("JARVIS_HUB_SEMANTIC", None)
        report = evaluate(args.split)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"split {report['split']} ({report['queries']} queries); sensitive rejected: {report['sensitive_rejected']}")
        for name in ("keyword", "hybrid"):
            r = report[name]
            print(f"{name:8} " + ("unavailable" if r is None else
                  f"R@1 {r['recall@1']}  R@3 {r['recall@3']}  MRR {r['mrr']}  abstain {r['abstain_accuracy']}  leaks {r['leaks']}"))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
    raise SystemExit(main())
