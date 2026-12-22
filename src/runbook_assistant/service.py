"""The HTTP service.

    POST /v1/ask     {"question": "..."}
    POST /v1/alert   {"name": "...", "labels": {...}, "summary": "...", "description": "...",
                      "log_excerpt": "..."}
    GET  /healthz    process is up
    GET  /readyz     index is loaded and non-empty
    GET  /metrics    Prometheus text format

Every /v1 request needs an `X-API-Key` header matching one of RUNBOOK_API_KEYS.
"""

from __future__ import annotations

import asyncio
import contextvars
import hashlib
import hmac
import json
import logging
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, Counter, Histogram, generate_latest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .limits import RateLimiter, TTLCache
from .pipeline import Pipeline, Result
from .query import Alert

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar("request_id", default="-")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
log = logging.getLogger("runbook_assistant")


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname.lower(),
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        entry.update(getattr(record, "fields", {}))
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        return json.dumps(entry)


def configure_logging() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    log.handlers[:] = [handler]
    log.setLevel(logging.INFO)
    log.propagate = False


Short = Annotated[str, StringConstraints(max_length=300)]
LabelKey = Annotated[str, StringConstraints(min_length=1, max_length=100)]


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: Annotated[str, StringConstraints(min_length=3, max_length=2000, strip_whitespace=True)]


class AlertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(max_length=200, strip_whitespace=True)] = ""
    labels: dict[LabelKey, Short] = Field(default_factory=dict, max_length=40)
    summary: Annotated[str, StringConstraints(max_length=1000)] = ""
    description: Annotated[str, StringConstraints(max_length=4000)] = ""
    log_excerpt: Annotated[str, StringConstraints(max_length=8000)] = ""

    @model_validator(mode="after")
    def _something_to_search(self) -> AlertRequest:
        if not (self.name or self.summary or self.description):
            raise ValueError("give at least one of name, summary or description")
        return self


def render(result: Result) -> dict:
    cited = {c for step in result.answer.steps for c in step.citations}
    return {
        "covered": result.answer.covered,
        "refusal_reason": result.answer.refusal_reason or None,
        "steps": [
            {"n": n, "text": step.text, "citations": list(step.citations), "support": step.support}
            for n, step in enumerate(result.answer.steps, start=1)
        ],
        "sources": [
            {
                "id": hit.section.id,
                "heading": hit.section.heading,
                "url": hit.section.url,
                "licence": hit.section.licence,
                "score": round(hit.score, 4),
                "cited": hit.section.id in cited,
            }
            for hit in result.hits
        ],
        "generator": result.answer.generator,
        "fallback_reason": result.answer.fallback_reason or None,
        "mode": result.mode,
        "timings_ms": {"retrieve": round(result.retrieve_ms, 1), "generate": round(result.generate_ms, 1)},
    }


def create_app(settings: Settings | None = None, pipeline: Pipeline | None = None) -> FastAPI:
    settings = settings or Settings()
    if not settings.api_keys:
        raise RuntimeError("RUNBOOK_API_KEYS is empty: set at least one API key in the environment")
    key_names = {hashlib.sha256(k.encode()).hexdigest()[:12]: k for k in settings.api_keys}

    registry = CollectorRegistry()
    requests_total = Counter(
        "runbook_requests_total",
        "Requests by endpoint and status.",
        ["endpoint", "status"],
        registry=registry,
    )
    latency = Histogram(
        "runbook_request_seconds",
        "Request latency.",
        ["endpoint"],
        registry=registry,
        buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120),
    )
    answers_total = Counter(
        "runbook_answers_total",
        "Answers by outcome and generator.",
        ["outcome", "generator"],
        registry=registry,
    )
    cache_total = Counter("runbook_cache_total", "Cache lookups.", ["result"], registry=registry)
    fallbacks_total = Counter(
        "runbook_llm_fallbacks_total", "Model call failed, extractive used.", registry=registry
    )
    limited_total = Counter(
        "runbook_rate_limited_total", "Requests rejected by the rate limit.", registry=registry
    )

    limiter = RateLimiter(settings.rate_limit_per_minute)
    cache = TTLCache(settings.cache_size, settings.cache_ttl_s)
    state: dict[str, Pipeline | None] = {"pipeline": pipeline}

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        configure_logging()
        if state["pipeline"] is None:
            state["pipeline"] = await run_in_threadpool(Pipeline.from_settings, settings)
        p = state["pipeline"]
        log.info("started", extra={"fields": {"sections": p.retriever.store.count(), "mode": p.mode()}})
        yield

    app = FastAPI(title="runbook-assistant", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def envelope(request: Request, call_next):
        supplied = request.headers.get("x-request-id", "")
        rid = supplied if _REQUEST_ID.match(supplied) else uuid.uuid4().hex
        request_id_var.set(rid)
        endpoint = request.url.path if request.url.path in KNOWN_PATHS else "other"
        start = time.perf_counter()
        declared = request.headers.get("content-length", "0")
        if not declared.isdigit() or int(declared) > settings.max_body_bytes:
            response: Response = JSONResponse({"detail": "request body too large"}, status_code=413)
        elif request.method == "POST" and len(await request.body()) > settings.max_body_bytes:
            # Covers chunked uploads that declare no length. Starlette caches the body for the handler.
            response = JSONResponse({"detail": "request body too large"}, status_code=413)
        else:
            response = await call_next(request)
        elapsed = time.perf_counter() - start
        response.headers["X-Request-ID"] = rid
        requests_total.labels(endpoint, str(response.status_code)).inc()
        latency.labels(endpoint).observe(elapsed)
        if endpoint.startswith("/v1/") or response.status_code >= 400:
            log.info(
                "request",
                extra={
                    "fields": {
                        "method": request.method,
                        "path": endpoint,
                        "status": response.status_code,
                        "ms": round(elapsed * 1000, 1),
                    }
                },
            )
        return response

    def authorise(x_api_key: Annotated[str | None, Header()] = None) -> str:
        """Check the key in constant time, then apply that key's rate limit. Returns a key id for logs."""
        supplied = (x_api_key or "").encode()
        match = None
        for name, key in key_names.items():
            if hmac.compare_digest(supplied, key.encode()):
                match = name
        if match is None:
            raise HTTPException(status_code=401, detail="missing or invalid API key")
        allowed, wait = limiter.allow(match)
        if not allowed:
            limited_total.inc()
            raise HTTPException(
                status_code=429,
                detail="rate limit exceeded",
                headers={"Retry-After": str(max(1, round(wait)))},
            )
        return match

    async def respond(kind: str, payload: dict, call) -> dict:
        p = state["pipeline"]
        blob = json.dumps([kind, payload, p.mode(), p.llm(), p.retriever.store.version()], sort_keys=True)
        key = hashlib.sha256(blob.encode()).hexdigest()
        cached = cache.get(key)
        if cached is not None:
            cache_total.labels("hit").inc()
            return cached | {"request_id": request_id_var.get(), "cached": True}
        cache_total.labels("miss").inc()
        try:
            result: Result = await asyncio.wait_for(run_in_threadpool(call, p), settings.request_timeout_s)
        except TimeoutError:
            # The worker thread cannot be cancelled; it finishes in the background and its result is dropped.
            raise HTTPException(status_code=504, detail="timed out") from None
        body = render(result)
        answers_total.labels("answered" if body["covered"] else "refused", body["generator"]).inc()
        if body["fallback_reason"]:
            fallbacks_total.inc()
        else:
            cache.put(key, body)  # a degraded answer is not cached
        log.info(
            "answer",
            extra={
                "fields": {
                    "kind": kind,
                    "covered": body["covered"],
                    "refusal_reason": body["refusal_reason"],
                    "generator": body["generator"],
                    "steps": len(body["steps"]),
                    "top_source": body["sources"][0]["id"] if body["sources"] else None,
                    **body["timings_ms"],
                }
            },
        )
        return body | {"request_id": request_id_var.get(), "cached": False}

    @app.post("/v1/ask")
    async def ask(body: AskRequest, _: str = Depends(authorise)) -> dict:
        return await respond("ask", body.model_dump(), lambda p: p.ask(body.question))

    @app.post("/v1/alert")
    async def alert(body: AlertRequest, _: str = Depends(authorise)) -> dict:
        return await respond("alert", body.model_dump(), lambda p: p.alert(Alert(**body.model_dump())))

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> JSONResponse:
        p = state["pipeline"]
        sections = p.retriever.store.count() if p else 0
        ready = sections > 0
        detail = {
            "ready": ready,
            "sections": sections,
            "mode": p.mode() if p else None,
            "llm": await run_in_threadpool(p.llm) if p else None,
        }
        return JSONResponse(detail, status_code=200 if ready else 503)

    @app.get("/metrics")
    async def metrics() -> Response:
        return Response(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)

    return app


KNOWN_PATHS = frozenset({"/v1/ask", "/v1/alert", "/healthz", "/readyz", "/metrics"})


def app_from_env() -> FastAPI:
    """Factory for `uvicorn runbook_assistant.service:app_from_env --factory`."""
    return create_app()
