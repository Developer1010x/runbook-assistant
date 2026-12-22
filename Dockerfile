# Not built or run during development of this repository (no Docker on the machine): see README, "Unverified".
FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.13 /uv /usr/local/bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN uv sync --frozen --no-dev --extra models
COPY data/sources.json ./data/sources.json
COPY data/corpus ./data/corpus
# Build the index into the image, so a container starts ready and needs no network.
ENV RUNBOOK_INDEX=/app/index/runbooks.db RUNBOOK_MODEL_CACHE=/app/models
RUN uv run --no-sync runbook-assistant ingest \
 && uv run --no-sync python -c "from runbook_assistant.embed import load_reranker; load_reranker('fastembed', '/app/models')"

FROM python:3.12-slim
RUN useradd --system --uid 10001 --home-dir /app app
WORKDIR /app
COPY --from=build --chown=app:app /app /app
ENV PATH=/app/.venv/bin:$PATH \
    RUNBOOK_INDEX=/app/index/runbooks.db \
    RUNBOOK_MODEL_CACHE=/app/models \
    HF_HUB_OFFLINE=1 \
    PYTHONUNBUFFERED=1
USER app
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=3s --start-period=40s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/readyz', timeout=2).status == 200 else 1)"
# 0.0.0.0 inside the container; compose.yaml publishes the port on the host's loopback only.
CMD ["runbook-assistant", "serve", "--host", "0.0.0.0", "--port", "8080"]
