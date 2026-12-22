"""One object that wires the store, the retriever and the generator together."""

from __future__ import annotations

import time
from dataclasses import dataclass

from .config import Settings
from .embed import load_embedder, load_reranker
from .generate import Answer, answer, ollama_has_model
from .query import Alert, SearchPlan, plan_alert, plan_question
from .retrieve import Hit, Retriever
from .store import Store


@dataclass(frozen=True)
class Result:
    answer: Answer
    hits: list[Hit]
    mode: str
    retrieve_ms: float
    generate_ms: float


class Pipeline:
    def __init__(self, settings: Settings, retriever: Retriever):
        self.settings = settings
        self.retriever = retriever

    @classmethod
    def from_settings(cls, settings: Settings) -> Pipeline:
        store = Store(settings.index_path)
        embedder = load_embedder(settings.embed_backend, settings.model_cache)
        reranker = load_reranker(settings.rerank_backend, settings.model_cache)
        return cls(settings, Retriever(store, embedder, reranker))

    def mode(self) -> str:
        """The configured mode, or the best one the loaded models allow."""
        available = self.retriever.available_modes()
        return self.settings.mode if self.settings.mode in available else available[-1]

    def llm(self) -> str:
        s = self.settings
        if s.llm == "none":
            return "none"
        if s.llm == "ollama" or ollama_has_model(s.ollama_host, s.ollama_model):
            return "ollama"
        return "none"

    def run(self, plan: SearchPlan, *, mode: str | None = None, llm: str | None = None) -> Result:
        s = self.settings
        mode = mode or self.mode()
        start = time.perf_counter()
        hits = self.retriever.search(plan, mode, s.top_k)
        mid = time.perf_counter()
        result = answer(
            plan.rerank_query,
            hits,
            llm=llm or self.llm(),
            ollama_host=s.ollama_host,
            ollama_model=s.ollama_model,
            llm_timeout_s=s.llm_timeout_s,
            # The threshold is a cross-encoder logit; it means nothing for the other modes.
            refuse_below=s.refuse_below if mode == "hybrid_rerank" else None,
            min_support=s.min_support,
        )
        end = time.perf_counter()
        return Result(result, hits, mode, (mid - start) * 1000, (end - mid) * 1000)

    def ask(self, question: str, **kw) -> Result:
        return self.run(plan_question(question), **kw)

    def alert(self, alert: Alert, **kw) -> Result:
        return self.run(plan_alert(alert), **kw)
