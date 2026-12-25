# Memory retrieval benchmark

Dataset: `tests/data/memory_benchmark.json`: 30 memories (including 5 distractors and 2
conflicting pairs where the newer record is correct) and 24 queries, most of them
paraphrases that share few words with the answer. Reproduce with:

```bash
python scripts/benchmark_memory.py          # needs `ollama pull nomic-embed-text`
ECOSYSTEM_EMBED_TEST=1 python -m pytest tests/test_memory_semantic.py -k benchmark
```

Measured 2026-12-25 on the owner's laptop (CPU only, Ollama `nomic-embed-text`, 274 MB):

| Ranking | Recall@1 | Recall@3 | MRR |
| --- | --- | --- | --- |
| Keyword (previous behaviour) | 0.292 | 0.500 | 0.404 |
| Hybrid: 0.6 semantic + 0.3 keyword + 0.1 recency | **0.792** | **0.958** | **0.883** |

Remaining misses at rank 1 (all found within the top 3 except "music"):
"Which city am I based in now?" ranks the older Chennai record first (recency weight
too small to overcome the closer wording); "daily team sync", "languages I am good at",
"what is my dog called" place the answer second; "what do I play while revising" misses.

The model's documented `search_query:`/`search_document:` prefixes were tried and
scored lower on this dataset (MRR 0.852), so they are not used.

Behaviour: vectors are cached per memory and content hash, re-embedded after a
correction, pruned after deletion, and only the loopback Ollama endpoint is used.
Without the model, search falls back to keyword ranking and the API reports
`"semantic": false`. Chat recall uses hybrid ranking (minimum score 0.5) when the model
is available. Unit tests disable the real model (`JARVIS_HUB_SEMANTIC=0`) and test the
ranking logic with a deterministic fake embedder.
