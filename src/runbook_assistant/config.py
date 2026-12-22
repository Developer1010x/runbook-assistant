"""Settings, read once from the environment. No secret has a default value."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _float(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


@dataclass(frozen=True)
class Settings:
    index_path: str = field(
        default_factory=lambda: os.environ.get("RUNBOOK_INDEX", str(ROOT / ".index/runbooks.db"))
    )
    corpus_dir: str = field(
        default_factory=lambda: os.environ.get("RUNBOOK_CORPUS", str(ROOT / "data/corpus"))
    )
    sources_file: str = field(
        default_factory=lambda: os.environ.get("RUNBOOK_SOURCES", str(ROOT / "data/sources.json"))
    )
    model_cache: str = field(
        default_factory=lambda: os.environ.get("RUNBOOK_MODEL_CACHE", str(ROOT / ".cache/models"))
    )
    embed_backend: str = field(default_factory=lambda: os.environ.get("RUNBOOK_EMBEDDER", "fastembed"))
    rerank_backend: str = field(default_factory=lambda: os.environ.get("RUNBOOK_RERANKER", "fastembed"))
    mode: str = field(default_factory=lambda: os.environ.get("RUNBOOK_MODE", "hybrid_rerank"))
    top_k: int = field(default_factory=lambda: _int("RUNBOOK_TOP_K", 5))
    # Tuned on the development split only; a test checks it equals results/tuning.json.
    refuse_below: float = field(default_factory=lambda: _float("RUNBOOK_REFUSE_BELOW", 1.51))
    min_support: float = field(default_factory=lambda: _float("RUNBOOK_MIN_SUPPORT", 0.5))

    llm: str = field(default_factory=lambda: os.environ.get("RUNBOOK_LLM", "auto"))  # auto | ollama | none
    ollama_host: str = field(default_factory=lambda: os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"))
    ollama_model: str = field(default_factory=lambda: os.environ.get("RUNBOOK_OLLAMA_MODEL", "llama3.2:3b"))
    llm_timeout_s: float = field(default_factory=lambda: _float("RUNBOOK_LLM_TIMEOUT_S", 60.0))

    api_keys: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            k for k in os.environ.get("RUNBOOK_API_KEYS", "").split(",") if k.strip()
        )
    )
    rate_limit_per_minute: int = field(default_factory=lambda: _int("RUNBOOK_RATE_LIMIT_PER_MINUTE", 30))
    request_timeout_s: float = field(default_factory=lambda: _float("RUNBOOK_REQUEST_TIMEOUT_S", 90.0))
    max_body_bytes: int = field(default_factory=lambda: _int("RUNBOOK_MAX_BODY_BYTES", 32_768))
    cache_ttl_s: float = field(default_factory=lambda: _float("RUNBOOK_CACHE_TTL_S", 300.0))
    cache_size: int = field(default_factory=lambda: _int("RUNBOOK_CACHE_SIZE", 512))
