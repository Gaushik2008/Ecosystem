# Memory retrieval benchmark

All numbers below were measured on 2026-12-25 on the owner's laptop (8 CPU threads, no GPU)
with Ollama `nomic-embed-text` (274 MB). Reproduce:

```bash
ollama pull nomic-embed-text
python scripts/benchmark_memory_v2.py --split dev
python scripts/benchmark_memory_v2.py --split heldout
ECOSYSTEM_EMBED_TEST=1 python -m pytest tests/test_memory_semantic.py -k benchmark
```

## v2 (current): `tests/data/memory_benchmark_v2.json`

52 memories: 4 temporal pairs (one explicitly superseded), 4 project-scoped memories, one
deleted, one expired, two sensitive (must be rejected when saved) and 8 distractors. There
are 40 development and 40 held-out queries covering paraphrases, exact keywords, temporal
("now"/"these days"), historical ("before"/"previously"), superseded facts, project scope,
cross-project isolation, deleted, expired, sensitive and unanswerable questions. Weights,
the topic threshold and the abstention threshold were tuned **only on dev**. Held-out was
run once with the tuned settings.

| Split | Ranking | Recall@1 | Recall@3 | MRR | Abstains on unanswerable | Leaks* |
| --- | --- | --- | --- | --- | --- | --- |
| dev | keyword | 0.455 | 0.606 | 0.531 | 0/7 | 0 |
| dev | hybrid | 0.909 | 1.000 | 0.949 | 7/7 | 0 |
| **held-out** | keyword | 0.455 | 0.545 | 0.535 | 0/7 | 0 |
| **held-out** | **hybrid** | **0.909** | **1.000** | **0.944** | **7/7** | **0** |

\*A leak is any deleted, expired, rejected or other-project memory appearing anywhere in the
top 10. Both sensitive memories were rejected at save time.

Held-out misses at rank 1, all found at rank 2 or 3: "What new programming language am I
picking up?", "Does my computer have a graphics card?", "Which sport did I play before
badminton?" (a badminton-shop distractor ranks first).

Tuning steps on dev:

- **Topic threshold:** raised R@1 from 0.758 to 0.818 by fixing the temporal grouping.
  Same-subject pairs measure 0.57–0.69 similarity and unrelated pairs at most 0.53, so it is 0.55.
- **Weights:** a grid search chose 0.75 semantic, 0.25 keyword, 0 recency (R@1 0.909).
  Time preference now comes only from explicit wording, so ordinary questions are not
  biased towards recent memories.

## How time is handled

`temporal_intent()` labels a query `current` ("now", "currently", "these days", "still"…),
`past` ("before", "previously", "used to"…) or neither. For `current` and `past` queries,
memories about the same subject as the best match are ordered by time: newest first for
`current`, oldest first for `past`. Memories marked as superseded
(`POST /v1/memory/{id}/supersede`, `memory.supersede_memory`) rank behind their replacement
for current questions and ahead of it for historical ones. Other queries use the
weights unchanged.

## Thresholds

`ABSTAIN_SCORE = 0.5`. Unanswerable questions topped out at 0.498 (held-out), but some
correct answers score as low as 0.40. Chat recall therefore favours precision: it never
injects an unrelated memory, but a weakly matching correct one can be skipped. The memory
library search shows all results with their scores.

## v1 (24 questions, `tests/data/memory_benchmark.json`)

| Ranking | Recall@1 | Recall@3 | MRR |
| --- | --- | --- | --- |
| keyword | 0.292 | 0.500 | 0.404 |
| hybrid (first version) | 0.792 | 0.958 | 0.883 |
| hybrid (current) | 0.958 | 1.000 | 0.979 |

v1 shaped the original design, so it is not an independent test; the v2 held-out split is.
The model's `search_query:`/`search_document:` prefixes were tried on v1 and scored lower,
so they are not used.
