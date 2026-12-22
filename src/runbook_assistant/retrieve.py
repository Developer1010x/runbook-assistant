"""Retrieval: BM25 (FTS5), dense vectors, reciprocal rank fusion and cross-encoder reranking."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .corpus import Section
from .embed import Embedder, Reranker
from .query import SearchPlan
from .store import Store

MODES = ("bm25_raw", "bm25", "dense", "hybrid", "hybrid_rerank")
RRF_K = 60
CANDIDATES = 40  # per query, per retriever
RERANK_POOL = 30  # fused candidates the cross-encoder reads


@dataclass(frozen=True)
class Hit:
    section: Section
    score: float  # the score of the final stage (not comparable across modes)


def rrf(rankings: list[list[int]], k: int = RRF_K) -> list[tuple[int, float]]:
    """Reciprocal rank fusion: score(d) = sum over rankings of 1 / (k + rank of d)."""
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, rid in enumerate(ranking, start=1):
            scores[rid] = scores.get(rid, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))


class Retriever:
    def __init__(self, store: Store, embedder: Embedder | None = None, reranker: Reranker | None = None):
        self.store = store
        self.embedder = embedder
        self.reranker = reranker
        self._rids = np.zeros(0, dtype=np.int64)
        self._matrix = np.zeros((0, 0), dtype=np.float32)
        self.reload()

    def reload(self) -> None:
        """Read the vectors again (after an ingest)."""
        if self.embedder is not None:
            self._rids, self._matrix = self.store.vectors(self.embedder.name)

    def available_modes(self) -> tuple[str, ...]:
        modes = ["bm25_raw", "bm25"]
        if self.embedder is not None and len(self._rids):
            modes += ["dense", "hybrid"]
            if self.reranker is not None:
                modes.append("hybrid_rerank")
        return tuple(modes)

    def _dense(self, query: str, limit: int) -> list[int]:
        scores = self._matrix @ self.embedder.embed_query(query)
        top = np.argsort(-scores, kind="stable")[:limit]
        return [int(self._rids[i]) for i in top]

    def _lexical(self, query: str, limit: int) -> list[tuple[int, float]]:
        return self.store.lexical(query, limit)

    def search(self, plan: SearchPlan, mode: str, k: int) -> list[Hit]:
        if mode not in self.available_modes():
            raise ValueError(f"mode {mode!r} is not available; have {self.available_modes()}")

        if mode == "bm25_raw":
            ranked = self._lexical(plan.raw, k)
        else:
            rankings: list[list[int]] = []
            for query in plan.queries:
                if mode != "dense":
                    rankings.append([rid for rid, _ in self._lexical(query, CANDIDATES)])
                if mode != "bm25":
                    rankings.append(self._dense(query, CANDIDATES))
            ranked = rrf(rankings)
            if mode == "hybrid_rerank":
                pool = [rid for rid, _ in ranked[:RERANK_POOL]]
                scores = self.reranker.score(plan.rerank_query, self.store.texts(pool))
                ranked = sorted(zip(pool, scores, strict=True), key=lambda item: (-item[1], item[0]))
        ranked = ranked[:k]
        sections = self.store.get_many([rid for rid, _ in ranked])
        return [Hit(section=s, score=float(score)) for s, (_, score) in zip(sections, ranked, strict=True)]
