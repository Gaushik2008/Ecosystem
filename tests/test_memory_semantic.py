"""Hybrid memory retrieval. Logic tests use a deterministic fake embedder (not a real model);
the benchmark test uses the real local Ollama embedding model and is skipped when it is absent."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from jarvis_hub import memory, memory_semantic as ms

GROUPS = [{"dog", "puppy", "retriever", "pet"}, {"coffee", "espresso", "drink"}, {"city", "moved", "bengaluru", "chennai", "live"}]


class FakeEmbedder:
    """Bag-of-concepts vectors: words in the same group map to the same axis."""
    model = "fake-concepts"

    def __init__(self):
        self.calls = []

    def __call__(self, texts, **_):
        self.calls.append(list(texts))
        out = []
        for t in texts:
            words = set(t.lower().replace("?", "").replace(".", "").split())
            out.append([float(len(words & g)) for g in GROUPS] + [0.01])
        return out


def test_semantic_match_without_shared_words_and_cache_reuse():
    emb = FakeEmbedder()
    dog = memory.save_memory("Has a golden retriever named Bruno.")
    memory.save_memory("Drinks espresso every morning.")
    found = ms.search("what is my puppy called?", embed=emb, min_score=0.2)
    assert found["semantic"] and found["results"][0]["entry"].memory_id == dog.memory_id
    assert found["results"][0]["parts"]["keyword"] == 0
    ms.search("coffee", embed=emb)
    assert sum(len(c) for c in emb.calls) == 2 + 1 + 1  # documents embedded once, then one query per search


def test_correction_re_embeds_and_deletion_prunes():
    emb = FakeEmbedder()
    entry = memory.save_memory("Drinks espresso every morning.")
    ms.search("coffee", embed=emb)
    memory.correct_memory(entry.memory_id, "Has a puppy now.")
    assert ms.search("dog", embed=emb, min_score=0.2)["results"][0]["entry"].memory_id == entry.memory_id
    memory.delete_memory(entry.memory_id)
    assert ms.prune_orphans() == 1


def test_newer_conflicting_memory_ranks_first_on_ties():
    emb = FakeEmbedder()
    old = memory.save_memory("I live in Chennai.", dedup=False)
    new = memory.save_memory("Moved to Bengaluru.", dedup=False)
    conn = memory._connect()
    conn.execute("UPDATE memory_entries SET updated_at=? WHERE memory_id=?", (time.time() - 400 * 86400, old.memory_id))
    conn.commit()
    conn.close()
    ranked = [r["entry"].memory_id for r in ms.search("which city now", embed=emb, min_score=0)["results"]]
    assert ranked.index(new.memory_id) < ranked.index(old.memory_id)


def test_falls_back_to_keywords_offline_and_respects_filters():
    memory.save_memory("Deploys go through Vercel previews.", scope="global")
    offline = ms.search("vercel deploys")  # conftest disables the real embedder
    assert offline["semantic"] is False and "keyword" in offline["note"]
    assert offline["results"][0]["entry"].content.startswith("Deploys")
    assert ms.search("vercel", scope="project", project="other", embed=FakeEmbedder())["results"] == []
    with pytest.raises(ValueError):
        ms.search("  ")


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_EMBED_TEST") != "1",
                    reason="Real-model benchmark: set ECOSYSTEM_EMBED_TEST=1 with nomic-embed-text in local Ollama")
def test_benchmark_with_the_real_local_model(tmp_path):
    env = {**os.environ, "JARVIS_HUB_SEMANTIC": "1", "PYTHONPATH": str(Path(ms.__file__).parents[1])}
    script = Path(__file__).parents[1] / "scripts" / "benchmark_memory.py"
    out = subprocess.run([sys.executable, str(script), "--json"], env=env, capture_output=True, text=True, timeout=600)
    report = json.loads(out.stdout)
    assert report["hybrid"], report["note"]
    assert report["hybrid"]["mrr"] > report["keyword"]["mrr"] + 0.2
    assert report["hybrid"]["recall@3"] >= 0.85


@pytest.mark.parametrize("query,intent", [
    ("Where do I live now?", "current"), ("Do I still play football?", "current"),
    ("Where did I live before moving?", "past"), ("What phone did I use previously?", "past"),
    ("What is my dog called?", None), ("Which database was it before, and what is it now?", "current"),
])
def test_temporal_intent(query, intent):
    assert ms.temporal_intent(query) == intent


def test_superseded_memory_loses_for_current_questions_but_answers_historical_ones():
    emb = FakeEmbedder()
    old = memory.save_memory("I live in Chennai.", dedup=False)
    new = memory.save_memory("Moved to Bengaluru.", dedup=False)
    conn = memory._connect()
    conn.execute("UPDATE memory_entries SET updated_at=? WHERE memory_id=?", (time.time() + 3600, old.memory_id))
    conn.commit()  # the outdated record is even the most recently touched one
    conn.close()
    memory.supersede_memory(old.memory_id, new.memory_id)
    now = [r["entry"].memory_id for r in ms.search("which city do I live in now", embed=emb, min_score=0)["results"]]
    before = [r["entry"].memory_id for r in ms.search("which city did I live in before", embed=emb, min_score=0)["results"]]
    assert now[0] == new.memory_id and before[0] == old.memory_id
    with pytest.raises(ValueError):
        memory.supersede_memory(old.memory_id, old.memory_id)


@pytest.mark.skipif(os.environ.get("ECOSYSTEM_EMBED_TEST") != "1", reason="Real-model held-out benchmark (opt-in)")
def test_heldout_benchmark_targets():
    env = {**os.environ, "PYTHONPATH": str(Path(ms.__file__).parents[1])}
    script = Path(__file__).parents[1] / "scripts" / "benchmark_memory_v2.py"
    out = subprocess.run([sys.executable, str(script), "--split", "heldout", "--json"], env=env,
                         capture_output=True, text=True, timeout=900)
    r = json.loads(out.stdout)
    h = r["hybrid"]
    assert r["sensitive_rejected"] and h["leaks"] == 0 and h["abstain_accuracy"] == 1.0
    assert h["recall@1"] >= 0.90 and h["recall@3"] >= 0.95 and h["mrr"] >= 0.90
