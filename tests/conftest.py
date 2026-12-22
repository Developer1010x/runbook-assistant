import json

import pytest

from runbook_assistant.config import Settings
from runbook_assistant.embed import HashEmbedder
from runbook_assistant.ingest import ingest
from runbook_assistant.pipeline import Pipeline
from runbook_assistant.retrieve import Retriever
from runbook_assistant.store import Store
from runbook_assistant.text import content_words

DOCS = {
    "PodCrashLooping.md": """---
title: Pod Crash Looping
---

# PodCrashLooping

## Meaning

The pod is in CrashLoopBackOff: the container starts, exits, and is restarted again and again.

## Mitigation

- Check the pod events with `kubectl describe pod`.
- Read the logs of the previous container with `kubectl logs --previous`.
- Roll back the last deployment if the crash started after a release.
""",
    "DiskFull.md": """# Disk filling up

## Diagnosis

Find what uses the space on the volume before deleting anything.

```
df -h
du -xh /var | sort -h | tail
```

## Fix

1. Rotate and compress the application logs under /var/log.
2. Expand the persistent volume claim if the data growth is expected.
""",
    "Replication.md": """# Database replication lag

## Symptoms

Replicas fall behind the primary and read queries return stale rows.

## Resolution

- Look for long running transactions on the primary and cancel them.
- Check that the replica disk is not saturated.
""",
}


class WordOverlapReranker:
    """Stand-in for the cross-encoder: counts shared content words."""

    name = "overlap"

    def score(self, query, documents):
        q = set(content_words(query))
        return [float(len(q & set(content_words(d)))) for d in documents]


@pytest.fixture
def corpus(tmp_path):
    root = tmp_path / "corpus" / "demo"
    root.mkdir(parents=True)
    for name, text in DOCS.items():
        (root / name).write_text(text)
    sources = tmp_path / "sources.json"
    sources.write_text(
        json.dumps(
            {
                "corpus": [
                    {
                        "name": "demo",
                        "repo": "https://example.org/demo.git",
                        "commit": "abc",
                        "licence": "MIT",
                    }
                ]
            }
        )
    )
    return tmp_path / "corpus", sources


@pytest.fixture
def pipeline(corpus, tmp_path):
    corpus_dir, sources = corpus
    store = Store(tmp_path / "index.db")
    embedder = HashEmbedder()
    ingest(store, corpus_dir, sources, embedder)
    settings = Settings(
        index_path=str(tmp_path / "index.db"),
        embed_backend="hash",
        rerank_backend="none",
        llm="none",
        refuse_below=1.0,
        api_keys=("test-key",),
        rate_limit_per_minute=5,
    )
    return Pipeline(settings, Retriever(store, embedder, WordOverlapReranker()))
