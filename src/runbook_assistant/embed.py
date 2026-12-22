"""Embedding and reranking back ends.

`fastembed` runs the models through ONNX Runtime, which keeps PyTorch out of the
service image. `HashEmbedder` is a deterministic stand-in with no model file: it lets
the tests and the offline CI gate exercise the dense code path, and is not a
semantic model.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Protocol

import numpy as np

from .text import content_words

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
RERANK_MODEL = "Xenova/ms-marco-MiniLM-L-6-v2"


class Embedder(Protocol):
    name: str

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray: ...
    def embed_query(self, text: str) -> np.ndarray: ...


class Reranker(Protocol):
    name: str

    def score(self, query: str, documents: Sequence[str]) -> list[float]: ...


def _unit(matrix: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return (matrix / np.maximum(norms, 1e-12)).astype(np.float32)


class HashEmbedder:
    """Feature hashing of content words into a fixed number of buckets."""

    def __init__(self, dim: int = 256):
        self.dim = dim
        self.name = f"hash-{dim}"

    def _one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        for word in content_words(text):
            digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            vec[bucket] += 1.0 if digest[4] & 1 else -1.0
        return vec

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return (
            _unit(np.vstack([self._one(t) for t in texts])) if texts else np.zeros((0, self.dim), np.float32)
        )

    def embed_query(self, text: str) -> np.ndarray:
        return _unit(self._one(text)[None, :])[0]


class FastEmbedder:
    def __init__(self, model: str = EMBED_MODEL, cache_dir: str | None = None, threads: int = 4):
        from fastembed import TextEmbedding

        self.name = model
        self._model = TextEmbedding(model_name=model, cache_dir=cache_dir, threads=threads)

    def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        return _unit(np.vstack(list(self._model.embed(list(texts), batch_size=16))))

    def embed_query(self, text: str) -> np.ndarray:
        return _unit(np.vstack(list(self._model.query_embed(text))))[0]


class FastReranker:
    def __init__(self, model: str = RERANK_MODEL, cache_dir: str | None = None, threads: int = 4):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.name = model
        self._model = TextCrossEncoder(model_name=model, cache_dir=cache_dir, threads=threads)

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        return [float(s) for s in self._model.rerank(query, list(documents), batch_size=16)]


def load_embedder(backend: str, cache_dir: str | None = None) -> Embedder | None:
    if backend == "none":
        return None
    if backend == "hash":
        return HashEmbedder()
    if backend == "fastembed":
        return FastEmbedder(cache_dir=cache_dir)
    raise ValueError(f"unknown embedding backend {backend!r}")


def load_reranker(backend: str, cache_dir: str | None = None) -> Reranker | None:
    if backend == "none":
        return None
    if backend == "fastembed":
        return FastReranker(cache_dir=cache_dir)
    raise ValueError(f"unknown reranker backend {backend!r}")
