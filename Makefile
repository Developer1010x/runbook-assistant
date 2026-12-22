UV ?= uv
export TOKENIZERS_PARALLELISM := false

.PHONY: setup fetch ingest ingest-lexical test lint format serve eval-dev eval-heldout eval-llm report gate clean

setup:            ## install dependencies (with the ONNX models extra)
	$(UV) sync --extra models

fetch:            ## rebuild data/corpus from the pinned upstream commits
	$(UV) run python scripts/fetch_corpus.py

ingest:           ## index the corpus: FTS5 + embeddings (downloads about 150 MB of models once)
	$(UV) run runbook-assistant ingest

ingest-lexical:   ## index without embeddings (no model download; BM25 modes only)
	$(UV) run runbook-assistant ingest --embedder none

test:
	$(UV) run pytest -q

lint:
	$(UV) run ruff check src tests scripts
	$(UV) run ruff format --check src tests scripts

format:
	$(UV) run ruff format src tests scripts

serve:            ## needs RUNBOOK_API_KEYS in the environment; listens on 127.0.0.1:8080
	$(UV) run runbook-assistant serve

eval-dev:         ## retrieval + extractive answers on the development split; tunes the refusal threshold
	$(UV) run runbook-assistant eval --split dev

eval-heldout:     ## scored once; refuses to overwrite an existing result
	$(UV) run runbook-assistant eval --split heldout

eval-llm:         ## answers written by the Ollama model on the held-out split
	$(UV) run runbook-assistant eval --split heldout --llm ollama --answers-only

report:
	$(UV) run runbook-assistant eval --report

gate:             ## the offline check CI runs: BM25 recall@5 on dev must stay above the threshold
	RUNBOOK_INDEX=.index/gate.db $(UV) run runbook-assistant ingest --embedder none
	RUNBOOK_INDEX=.index/gate.db $(UV) run runbook-assistant eval --gate $(GATE_MIN)

GATE_MIN ?= 0.90

clean:
	rm -rf .index .pytest_cache .ruff_cache
