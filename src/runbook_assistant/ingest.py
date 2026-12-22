"""Ingestion: Markdown files -> sections -> SQLite (FTS5 + vectors), incrementally."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from .corpus import iter_corpus
from .embed import Embedder
from .store import IngestStats, Store

BATCH = 64


def ingest(store: Store, corpus_dir: Path, sources_file: Path, embedder: Embedder | None) -> IngestStats:
    """Bring the index in line with the corpus.

    Unchanged sections (same id, same content hash) are not touched and keep their
    vectors. Changed sections are re-indexed and re-embedded. Sections that no longer
    exist are removed. Switching the embedding model embeds everything once for the
    new model name.
    """
    stats, _ = store.sync(list(iter_corpus(corpus_dir, sources_file)))
    embedded = 0
    if embedder is not None:
        todo = store.missing_vectors(embedder.name)
        for start in range(0, len(todo), BATCH):
            rids = todo[start : start + BATCH]
            store.put_vectors(embedder.name, rids, embedder.embed_documents(store.texts(rids)))
            embedded += len(rids)
    return replace(stats, embedded=embedded)
