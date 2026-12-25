"""Hybrid memory retrieval: local embeddings (Ollama on loopback) + keyword + recency.

Vectors are cached per memory and content hash in the memory database, rebuilt
when a memory is corrected and dropped when it is deleted. When the local
embedding model is unavailable, search falls back to keyword ranking and says so.
No text leaves the machine: only the configured loopback Ollama endpoint is used."""
from __future__ import annotations

import array
import hashlib
import json
import math
import os
import time
import urllib.request
from typing import Callable, Optional

from jarvis_hub import memory

DEFAULT_MODEL = "nomic-embed-text"
WEIGHTS = {"semantic": 0.6, "keyword": 0.3, "recency": 0.1}
MAX_BATCH = 64
MAX_RESPONSE = 16 * 1024 * 1024
Embedder = Callable[[list], list]


class EmbeddingUnavailable(RuntimeError):
    pass


def model_name() -> str:
    return os.environ.get("JARVIS_HUB_EMBED_MODEL", DEFAULT_MODEL)


def ollama_embedder(texts: list, *, query: bool = False) -> list:  # noqa: ARG001 - kept for embedders that distinguish queries
    """Embed with the configured loopback Ollama endpoint; raise when unavailable."""
    from jarvis_hub import local_ai
    from jarvis_hub.http_client import build_opener
    try:
        endpoint = local_ai._endpoint()
        req = urllib.request.Request(endpoint + "/api/embed", method="POST",
                                     data=json.dumps({"model": model_name(), "input": texts}).encode(),
                                     headers={"Content-Type": "application/json"})
        with build_opener(endpoint).open(req, timeout=60) as response:
            raw = response.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise EmbeddingUnavailable("Embedding response too large.")
        vectors = json.loads(raw)["embeddings"]
    except EmbeddingUnavailable:
        raise
    except Exception as exc:  # noqa: BLE001 - any failure means "fall back to keywords"
        raise EmbeddingUnavailable(f"Local embedding model unavailable ({type(exc).__name__}).") from None
    if len(vectors) != len(texts) or not all(isinstance(v, list) and v for v in vectors):
        raise EmbeddingUnavailable("Embedding response did not match the request.")
    return vectors


def _disabled(texts, **_):
    raise EmbeddingUnavailable("Semantic search is disabled (JARVIS_HUB_SEMANTIC=0).")


def _norm(vector) -> array.array:
    length = math.sqrt(sum(x * x for x in vector)) or 1.0
    return array.array("f", (x / length for x in vector))


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _ensure_table(conn) -> None:
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_embeddings (
        memory_id TEXT PRIMARY KEY, model TEXT NOT NULL, content_hash TEXT NOT NULL, vector BLOB NOT NULL)""")


def _vectors(entries, embed: Embedder, model: str) -> dict:
    """Cached unit vectors for entries, embedding only new or changed content."""
    conn = memory._connect()
    try:
        _ensure_table(conn)
        rows = {r["memory_id"]: r for r in conn.execute(
            "SELECT memory_id, model, content_hash, vector FROM memory_embeddings")}
        out, missing = {}, []
        for e in entries:
            row = rows.get(e.memory_id)
            if row and row["model"] == model and row["content_hash"] == _hash(e.content):
                vec = array.array("f")
                vec.frombytes(row["vector"])
                out[e.memory_id] = vec
            else:
                missing.append(e)
        for start in range(0, len(missing), MAX_BATCH):
            batch = missing[start:start + MAX_BATCH]
            for e, vec in zip(batch, embed([e.content for e in batch])):
                out[e.memory_id] = unit = _norm(vec)
                conn.execute("INSERT OR REPLACE INTO memory_embeddings VALUES (?,?,?,?)",
                             (e.memory_id, model, _hash(e.content), unit.tobytes()))
        return out
    finally:
        conn.commit()
        conn.close()


def prune_orphans() -> int:
    """Drop cached vectors of deleted memories (all scopes, expired included)."""
    live = {e.memory_id for e in memory.retrieve_memories(limit=10**6, include_expired=True)}
    conn = memory._connect()
    try:
        _ensure_table(conn)
        gone = [r[0] for r in conn.execute("SELECT memory_id FROM memory_embeddings") if r[0] not in live]
        conn.executemany("DELETE FROM memory_embeddings WHERE memory_id=?", [(g,) for g in gone])
        conn.commit()
        return len(gone)
    finally:
        conn.close()


def search(query: str, *, limit: int = 10, embed: Optional[Embedder] = None, min_score: float = 0.35,
           now: Optional[float] = None, **filters) -> dict:
    """Hybrid ranking. Returns {"semantic": bool, "note": str, "results": [{entry, score, parts}]}."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError("Provide a search query.")
    now = time.time() if now is None else now
    candidates = memory.retrieve_memories("", limit=10**6, **filters)
    if embed is None and os.environ.get("JARVIS_HUB_SEMANTIC") == "0":
        embed = _disabled
    embed = embed or ollama_embedder
    model = model_name() if embed is ollama_embedder else getattr(embed, "model", "custom")
    semantic, note, sims = True, "", {}
    try:
        vectors = _vectors(candidates, embed, model)
        qvec = _norm(embed([query], query=True)[0])
        sims = {mid: sum(a * b for a, b in zip(qvec, vec)) for mid, vec in vectors.items()}
    except EmbeddingUnavailable as exc:
        semantic, note = False, str(exc) + " Showing keyword matches only."
    results = []
    for e in candidates:
        kw = min(1.0, memory._relevance_score(e, query))
        sem = max(0.0, sims.get(e.memory_id, 0.0))
        rec = math.exp(-max(0.0, now - e.updated_at) / (90 * 86400))
        score = (WEIGHTS["semantic"] * sem + WEIGHTS["keyword"] * kw + WEIGHTS["recency"] * rec) if semantic else kw
        if (semantic and score >= min_score) or kw > 0:
            results.append({"entry": e, "score": round(score, 4),
                            "parts": {"semantic": round(sem, 4), "keyword": round(kw, 4), "recency": round(rec, 4)}})
    results.sort(key=lambda r: (r["score"], r["entry"].updated_at), reverse=True)
    return {"semantic": semantic, "model": model if semantic else None, "note": note, "results": results[:limit]}
