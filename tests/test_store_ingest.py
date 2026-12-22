import numpy as np

from runbook_assistant.embed import HashEmbedder
from runbook_assistant.ingest import ingest
from runbook_assistant.store import Store, fts_query


def test_ingest_is_incremental(corpus, tmp_path):
    corpus_dir, sources = corpus
    store = Store(tmp_path / "i.db")
    embedder = HashEmbedder()

    first = ingest(store, corpus_dir, sources, embedder)
    assert first.added == store.count() == 6 and first.embedded == 6

    again = ingest(store, corpus_dir, sources, embedder)
    assert (again.added, again.updated, again.deleted, again.unchanged, again.embedded) == (0, 0, 0, 6, 0)

    disk = corpus_dir / "demo" / "DiskFull.md"
    disk.write_text(disk.read_text().replace("Rotate and compress", "Truncate"))
    (corpus_dir / "demo" / "Replication.md").unlink()
    changed = ingest(store, corpus_dir, sources, embedder)
    assert (changed.added, changed.updated, changed.deleted, changed.unchanged) == (0, 1, 2, 3)
    assert changed.embedded == 1
    assert store.lexical("truncate", 5) and not store.lexical("rotate compress", 5)
    assert not store.lexical("replication", 5)
    assert len(store.vectors(embedder.name)[0]) == store.count() == 4


def test_new_embedding_model_embeds_everything_once(corpus, tmp_path):
    corpus_dir, sources = corpus
    store = Store(tmp_path / "i.db")
    ingest(store, corpus_dir, sources, None)
    assert len(store.vectors("hash-256")[0]) == 0
    assert ingest(store, corpus_dir, sources, HashEmbedder()).embedded == 6
    rids, matrix = store.vectors("hash-256")
    assert matrix.shape == (6, 256)
    assert np.allclose(np.linalg.norm(matrix, axis=1), 1.0, atol=1e-5)


def test_version_changes_on_write(corpus, tmp_path):
    corpus_dir, sources = corpus
    store = Store(tmp_path / "i.db")
    before = store.version()
    ingest(store, corpus_dir, sources, None)
    assert store.version() != before


def test_fts_query_cannot_inject_syntax(corpus, tmp_path):
    corpus_dir, sources = corpus
    store = Store(tmp_path / "i.db")
    ingest(store, corpus_dir, sources, None)
    assert fts_query('crash" OR NEAR(x y) * -- ; DROP') == '"crash" OR "near" OR "drop"'
    for hostile in ['"', "AND OR NOT", "pod:*", "a^2 (b", "'); DROP TABLE sections;--", ""]:
        store.lexical(hostile, 5)  # must not raise
    assert store.count() == 6


def test_lexical_ranks_the_matching_section_first(corpus, tmp_path):
    corpus_dir, sources = corpus
    store = Store(tmp_path / "i.db")
    ingest(store, corpus_dir, sources, None)
    top = store.get_many([store.lexical("replicas behind primary stale", 3)[0][0]])[0]
    assert top.id == "demo:Replication.md#symptoms"
