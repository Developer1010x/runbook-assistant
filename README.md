# runbook-assistant

A retrieval-augmented service for on-call work. Give it an alert (name, labels, a short
log excerpt) or a plain question. It finds the relevant sections in a corpus of
operations runbooks and returns numbered steps, each citing the section it came from.
If the runbooks do not cover the problem, it says so instead of guessing.

This is a portfolio project. It has not served real users or real incidents. What it
does have is a real corpus, a service with the usual operational controls, and an
evaluation on 298 labelled cases with the weak results reported next to the good ones.

* **Corpus**: 499 runbook pages from three public sources (Prometheus Operator runbooks,
  Kubernetes debugging docs, GitLab's runbooks), 4,235 sections, each pinned to an
  upstream commit and redistributed under its original licence.
* **Ingestion**: Markdown to sections with stable ids, into one SQLite file (FTS5 for
  BM25, float32 vectors for dense search). Re-ingestion only touches what changed.
* **Retrieval**: a rule-based query step that turns an alert payload into search
  queries, BM25 plus dense retrieval fused with reciprocal rank fusion, and a
  cross-encoder reranker.
* **Generation**: a local model through Ollama (`llama3.2:3b`), or a deterministic
  extractive fallback when no model is available. Every step must cite a retrieved
  section, every command must occur verbatim in the cited section, and unsupported
  steps are dropped. An answer with no surviving step is a refusal.
* **Service**: FastAPI with `/v1/ask`, `/v1/alert`, health and readiness endpoints,
  Prometheus metrics, JSON logs with a request id, API keys from the environment, a
  per-key rate limit, input limits, timeouts and a response cache.
* **Evaluation**: recall@k, MRR and nDCG for five retrieval modes against a plain BM25
  baseline; citation precision, a groundedness proxy, and refusal precision and recall
  for answers; a development split for tuning and a held-out split scored afterwards.

[EXPLAINED.md](EXPLAINED.md) walks through the design, the maths and the trade-offs, and
ends with interview questions.

How this differs from my two other retrieval repositories: `hybrid-rag-eval` is a
from-scratch teaching pipeline on 10 documents with no service; `colbert-rag`
implements late-interaction retrieval. This one uses library models and spends its
effort on the parts around them: a real corpus, alert handling, refusal, the service,
and a larger evaluation.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) (Python 3.12 is fetched automatically). The
corpus is in the repository, so nothing needs to be downloaded except the two models.

```bash
make setup            # install dependencies, including ONNX Runtime for the models
make ingest           # build .index/runbooks.db; downloads about 150 MB of models once
make test             # unit and service tests; no model needed
make lint

uv run runbook-assistant ask "etcd has no leader, what do I check?"
uv run runbook-assistant alert '{"name": "KubePodCrashLooping", "summary": "Pod is crash looping."}'
```

Without the models, `make ingest-lexical` builds a keyword-only index and the service
runs in BM25 mode.

Run the service (it listens on 127.0.0.1 only):

```bash
export RUNBOOK_API_KEYS="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
make serve

curl -s http://127.0.0.1:8080/v1/alert \
  -H "X-API-Key: $RUNBOOK_API_KEYS" -H 'Content-Type: application/json' \
  -d '{"name": "KubePodCrashLooping",
       "labels": {"namespace": "payments", "pod": "checkout-7d9f8c6b54-x2x9q", "severity": "warning"},
       "summary": "Pod is crash looping.",
       "log_excerpt": "Warning BackOff pod/checkout-7d9f8c6b54-x2x9q Back-off restarting failed container"}'
```

The response (shortened here; produced by the extractive generator):

```json
{
  "covered": true,
  "steps": [
    {"n": 1, "text": "Check template via `kubectl -n $NAMESPACE get pod $POD`.",
     "citations": ["prometheus-operator-runbooks:content/runbooks/kubernetes/KubePodCrashLooping.md#diagnosis"],
     "support": 1.0},
    {"n": 2, "text": "Check pod events via `kubectl -n $NAMESPACE describe pod $POD`.",
     "citations": ["prometheus-operator-runbooks:content/runbooks/kubernetes/KubePodCrashLooping.md#diagnosis"],
     "support": 1.0}
  ],
  "sources": [
    {"id": "prometheus-operator-runbooks:content/runbooks/kubernetes/KubePodCrashLooping.md#meaning",
     "heading": "Kube Pod Crash Looping > KubePodCrashLooping > Meaning",
     "url": "https://github.com/prometheus-operator/runbooks/blob/a685d14cf5128bb30e2bf935c3983decd772d885/content/runbooks/kubernetes/KubePodCrashLooping.md#meaning",
     "licence": "Apache-2.0", "score": 5.4694}
  ],
  "generator": "extractive",
  "mode": "hybrid_rerank"
}
```

A question about a system the corpus does not cover ("How do I recover a degraded ZFS
pool after replacing a failed disk?") returns `"covered": false`,
`"refusal_reason": "low_retrieval_score"` and no steps.

With Ollama running and `llama3.2:3b` pulled, the service uses the model
(`RUNBOOK_LLM=auto`, the default) and falls back to the extractive generator if the
call fails. All settings are environment variables; see [.env.example](.env.example)
and `src/runbook_assistant/config.py`.

| Endpoint | Purpose |
|---|---|
| `POST /v1/ask` | `{"question": "..."}` |
| `POST /v1/alert` | `{"name", "labels", "summary", "description", "log_excerpt"}`; at least one of name, summary, description |
| `GET /healthz` | process is up |
| `GET /readyz` | index loaded and non-empty; reports the retrieval mode and generator in use |
| `GET /metrics` | Prometheus text format |

## Architecture

```mermaid
flowchart TB
    subgraph Ingestion
        SRC[Public runbook repositories<br/>pinned commits] -->|scripts/fetch_corpus.py| MD[data/corpus/*.md<br/>+ licences + manifest]
        MD -->|corpus.py| SEC[Sections<br/>stable id, heading path, hash]
        SEC -->|store.sync<br/>insert / update / delete| DB[(SQLite<br/>sections + FTS5 + vectors)]
        SEC -->|only new or changed| EMB[bge-small-en-v1.5<br/>ONNX] --> DB
    end

    subgraph Request
        REQ[POST /v1/alert or /v1/ask] --> GUARD[API key, rate limit,<br/>size limits, request id]
        GUARD --> CACHE{cache hit?}
        CACHE -->|yes| RESP
        CACHE -->|no| QS[query.py<br/>alert to search queries,<br/>log signature]
        QS --> BM[BM25 via FTS5]
        QS --> DN[dense cosine]
        BM --> RRF[reciprocal rank fusion]
        DN --> RRF
        RRF --> RR[cross-encoder rerank<br/>top 30]
        RR --> GATE{top score<br/>above threshold?}
        GATE -->|no| REF[refusal]
        GATE -->|yes| GEN[Ollama llama3.2:3b<br/>or extractive fallback]
        GEN --> CHK[check each step:<br/>citation retrieved, command verbatim,<br/>word support]
        CHK -->|no step left| REF
        CHK --> RESP[steps with citations,<br/>source links and licences]
        REF --> RESP
    end

    DB -.-> BM
    DB -.-> DN
    RESP -.-> OBS[JSON logs, Prometheus metrics]
```

Choices, briefly (EXPLAINED.md has the reasoning):

* **SQLite with FTS5 and a vector column, not Postgres with pgvector.** Docker is not
  installed on the development machine, so a Postgres setup could not have been tested.
  At 4,235 sections one file and a brute-force dot product are enough.
* **ONNX models through `fastembed`, not PyTorch**, to keep the service's dependencies small.
* **Rule-based query step.** Deterministic and testable; no model call before retrieval.
* **Checks in code, not in the prompt.** The model is asked to cite and to refuse, and
  then its output is verified regardless.

## Evaluation

### The case set

298 cases in `data/eval/cases.jsonl`; [data/eval/README.md](data/eval/README.md)
describes each kind and its weaknesses in full.

| origin | cases | label source |
|---|---|---|
| kube-prometheus alert rules | 97 | the rule's own `runbook_url`, set by upstream maintainers |
| GitLab alert rules | 67 | the rule's own `runbook` annotation, set by upstream maintainers |
| model-written questions | 60 | the section the question was generated from. **Provisional, not human-reviewed** |
| alerts for systems absent from the corpus | 58 | unanswerable by construction (the system's name never occurs) |
| out-of-domain questions | 16 | unanswerable by construction. **Provisional, not human-reviewed** |

Things to know before reading the numbers:

* **No case has been reviewed by a person.** The 164 upstream alert labels were not
  chosen by this project, which is their strength, but they are document-level: any
  section of the linked page counts as relevant.
* **The model-written questions leak.** The model saw the gold section while writing,
  and on average 64% of a question's content words occur in that section. This favours
  keyword search. The same model is later the answer generator.
* **About half the alerts (78 of 164) have their name withheld** (`described` form) to imitate an alert
  whose local name differs from the upstream runbook. With the name present (`named`),
  kube-prometheus alerts are easy for BM25 because the runbook title is the alert name.
* **Split**: 149 development cases, 149 held-out, never sharing a gold document. The
  refusal threshold was tuned on development only. The parsing and checking rules for
  model output were written after looking at ten development cases. The held-out split
  was then scored once per generator (the run counter in `results/heldout.json` is 1),
  and nothing was changed in response to it. The one later edit to `evaluate.py` was a
  sentence in the report header.

`recall@k` below means "at least one gold section in the top k".

### Results

Copied from [results/results.md](results/results.md), which `runbook-assistant eval --report`
writes from the JSON files next to it. The only edits are the heading levels and the dropped
title line; a test compares the two files.

<!-- RESULTS:BEGIN -->
Written by `runbook-assistant eval --report` from the JSON files in this directory.

#### Held-out split

149 cases (113 answerable, 36 unanswerable), 4235 sections in the index. Run on 2026-12-22; held-out runs so far: 1.

##### Retrieval (answerable cases)

| mode | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 (95% CI) | nDCG@10 | MRR@10 minus bm25_raw (95% CI) | p50 ms |
|---|---|---|---|---|---|---|---|---|
| bm25_raw | 0.823 | 0.894 | 0.938 | 0.974 | 0.873 (0.818 to 0.921) | 0.731 | +0.000 (+0.000 to +0.000) | 2.6 |
| bm25 | 0.805 | 0.903 | 0.938 | 0.974 | 0.859 (0.803 to 0.909) | 0.698 | -0.013 (-0.041 to +0.013) | 2.6 |
| dense | 0.708 | 0.867 | 0.885 | 0.938 | 0.795 (0.733 to 0.857) | 0.639 | -0.077 (-0.136 to -0.025) | 20.4 |
| hybrid | 0.770 | 0.920 | 0.956 | 0.974 | 0.848 (0.792 to 0.898) | 0.713 | -0.024 (-0.066 to +0.016) | 25.6 |
| hybrid_rerank | 0.850 | 0.938 | 0.956 | 0.974 | 0.899 (0.851 to 0.942) | 0.722 | +0.027 (-0.019 to +0.073) | 1181.2 |

Recall@5 / MRR@10 by kind of case:

| mode | gitlab-rules/described | gitlab-rules/named | kube-prometheus/described | kube-prometheus/named | model-question |
|---|---|---|---|---|---|
| bm25_raw | 0.833 / 0.801 (n=18) | 0.882 / 0.855 (n=17) | 0.952 / 0.867 (n=21) | 1.000 / 0.906 (n=27) | 0.967 / 0.900 (n=30) |
| bm25 | 0.889 / 0.812 (n=18) | 0.941 / 0.828 (n=17) | 0.905 / 0.844 (n=21) | 0.963 / 0.876 (n=27) | 0.967 / 0.900 (n=30) |
| dense | 0.889 / 0.803 (n=18) | 0.941 / 0.874 (n=17) | 0.857 / 0.767 (n=21) | 0.926 / 0.853 (n=27) | 0.833 / 0.714 (n=30) |
| hybrid | 0.944 / 0.866 (n=18) | 1.000 / 0.870 (n=17) | 0.952 / 0.794 (n=21) | 1.000 / 0.890 (n=27) | 0.900 / 0.826 (n=30) |
| hybrid_rerank | 0.889 / 0.854 (n=18) | 1.000 / 0.941 (n=17) | 0.952 / 0.905 (n=21) | 1.000 / 0.957 (n=27) | 0.933 / 0.847 (n=30) |

##### Answers and refusals (refusal threshold 1.51)

| metric | extractive (hybrid_rerank) | llama3.2:3b (hybrid_rerank) |
|---|---|---|
| cases | 149 | 149 |
| unanswerable cases | 36 | 36 |
| refusal precision | 0.9722 | 0.6364 |
| refusal recall | 0.9722 | 0.9722 |
| answerable cases answered with a gold citation | 0.8938 | 0.6637 |
| citation precision (cited sections that are gold) | 0.5062 | 0.6166 |
| citations inside the retrieved set | 1.0 | 1.0 |
| groundedness proxy (mean word support of kept steps) | 0.9762 | 0.7682 |
| steps written by the generator | 655 | 638 |
| steps dropped by the check | 7 | 322 |
| of those, dropped because a command was not in the cited section | 0 | 195 |
| citations outside the retrieved set, removed | 0 | 7 |
| model calls that failed over to extractive | 0 | 0 |
| p50 seconds per answer | 0.0 | 12.67 |

#### Development split

149 cases (111 answerable, 38 unanswerable), 4235 sections in the index. Run on 2026-12-22; held-out runs so far: 1.

##### Retrieval (answerable cases)

| mode | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 (95% CI) | nDCG@10 | MRR@10 minus bm25_raw (95% CI) | p50 ms |
|---|---|---|---|---|---|---|---|---|
| bm25_raw | 0.847 | 0.919 | 0.928 | 0.982 | 0.893 (0.839 to 0.941) | 0.753 | +0.000 (+0.000 to +0.000) | 5.0 |
| bm25 | 0.820 | 0.946 | 0.955 | 0.973 | 0.884 (0.837 to 0.930) | 0.727 | -0.008 (-0.040 to +0.024) | 4.5 |
| dense | 0.775 | 0.910 | 0.946 | 0.982 | 0.849 (0.792 to 0.902) | 0.701 | -0.043 (-0.094 to +0.009) | 31.3 |
| hybrid | 0.838 | 0.955 | 0.973 | 0.991 | 0.902 (0.857 to 0.944) | 0.775 | +0.009 (-0.024 to +0.044) | 30.7 |
| hybrid_rerank | 0.874 | 0.982 | 0.982 | 0.991 | 0.926 (0.886 to 0.961) | 0.786 | +0.033 (-0.014 to +0.086) | 927.4 |

Recall@5 / MRR@10 by kind of case:

| mode | gitlab-rules/described | gitlab-rules/named | kube-prometheus/described | kube-prometheus/named | model-question |
|---|---|---|---|---|---|
| bm25_raw | 0.857 / 0.867 (n=14) | 1.000 / 0.972 (n=18) | 0.880 / 0.821 (n=25) | 0.958 / 0.944 (n=24) | 0.933 / 0.876 (n=30) |
| bm25 | 0.929 / 0.845 (n=14) | 1.000 / 0.972 (n=18) | 0.920 / 0.850 (n=25) | 1.000 / 0.889 (n=24) | 0.933 / 0.876 (n=30) |
| dense | 0.929 / 0.848 (n=14) | 1.000 / 0.944 (n=18) | 0.880 / 0.765 (n=25) | 0.958 / 0.917 (n=24) | 0.967 / 0.809 (n=30) |
| hybrid | 0.929 / 0.905 (n=14) | 1.000 / 0.944 (n=18) | 0.920 / 0.818 (n=25) | 1.000 / 0.979 (n=24) | 1.000 / 0.883 (n=30) |
| hybrid_rerank | 1.000 / 0.917 (n=14) | 1.000 / 0.917 (n=18) | 0.920 / 0.884 (n=25) | 1.000 / 0.979 (n=24) | 1.000 / 0.928 (n=30) |

##### Answers and refusals (refusal threshold 1.51)

| metric | extractive (hybrid_rerank) |
|---|---|
| cases | 149 |
| unanswerable cases | 38 |
| refusal precision | 0.9024 |
| refusal recall | 0.9737 |
| answerable cases answered with a gold citation | 0.9189 |
| citation precision (cited sections that are gold) | 0.5846 |
| citations inside the retrieved set | 1.0 |
| groundedness proxy (mean word support of kept steps) | 0.9746 |
| steps written by the generator | 621 |
| steps dropped by the check | 6 |
| of those, dropped because a command was not in the cited section | 0 |
| citations outside the retrieved set, removed | 0 |
| model calls that failed over to extractive | 0 |
| p50 seconds per answer | 0.0 |

#### Tuning (development split only)

Refusal threshold on the top cross-encoder score: 1.51 (dev refusal precision 0.9024, recall 0.9737, F1 0.9367).
<!-- RESULTS:END -->

### What the numbers say

All figures below are from the tables above or from the per-case files in `results/`.

**Retrieval**

* **Plain BM25 is a strong baseline here, and the full pipeline is not shown to beat it.**
  On the held-out split, BM25 over the raw payload reaches MRR@10 0.873 and recall@5
  0.938. Hybrid retrieval with reranking reaches 0.899 and 0.956. The paired difference in
  MRR@10 is +0.027 with a 95% interval of -0.019 to +0.073, which includes zero. The
  development split shows the same thing (+0.033, -0.014 to +0.086). The reranked mode
  costs about 454 times the baseline's median latency (1181.2 ms against 2.6 ms).
* **Dense retrieval alone is worse than the baseline** on held-out (-0.077, interval
  -0.136 to -0.025).
* **Fusion without reranking raises recall@5 (0.938 to 0.956) and lowers MRR@10 (0.873 to
  0.848).** It brings the right page into the top five more often and ranks it first
  less often.
* **The query step did not pay for itself overall.** `bm25` against `bm25_raw` on
  held-out: the same recall@5 (0.938) and a slightly lower MRR@10 (0.859 against 0.873).
  By kind of case it helped the GitLab alerts (recall@5 0.833 to 0.889 and 0.882 to
  0.941) and hurt the kube-prometheus ones (0.952 to 0.905 and 1.000 to 0.963).
* **Where reranking helped was the alerts**: held-out MRR@10 for kube-prometheus rose
  from 0.906 to 0.957 (named) and 0.867 to 0.905 (described), and for named GitLab alerts
  from 0.855 to 0.941. On the model-written questions it was lower than BM25 on held-out
  (0.847 against 0.900) and higher on development (0.928 against 0.876). With 30 such
  cases per split, and questions that share words with their gold section, neither
  direction means much.

**Refusals**

* **The retrieval-score gate works on this set**: with the extractive generator, 35 of
  the 36 unanswerable held-out cases were refused and 1 answerable case was refused
  wrongly (precision 0.972, recall 0.972). The unanswerable cases are about systems the
  corpus never names, which is the easy kind.
* **With the model, 20 answerable held-out cases were refused** (precision 0.636): 16
  because every step the model wrote failed the checks, 3 because the model declined,
  1 at the gate.

**Answers**

* **The checks removed half of what the model wrote**: 322 of 638 steps, 195 of them
  because a command in backticks did not occur verbatim in the cited section. 91 of
  the 113 model-written answers lost at least one step. `llama3.2:3b` rewrites
  commands, most often by replacing placeholders such as `$NAMESPACE`.
* **By these metrics the extractive fallback did better than the model.** Answerable
  cases answered with at least one gold citation: 0.894 extractive, 0.664 model. The
  model's citations were more often gold (0.617 against 0.506), because the extractive
  generator copies lines from all five retrieved sections.
* The check did what it was built for, at a high price. Loosening it or changing the
  model after seeing these numbers would be tuning on the held-out split, so it was
  left as it is. The next experiment, on the development split, would be a
  placeholder-aware command comparison and a larger model.

**Worst failures on held-out**

| case | what happened |
|---|---|
| `case-176`, KubeJobFailed with the name withheld | The whole query is "Job failed to complete." No mode put the runbook in the top 10; the top hits were unrelated GitLab alert pages. |
| `case-068`, PatroniIsDown with the name withheld | The query is "Patroni is down". The reranker put "scale down Patroni: stop Patroni service on the node" first and lost the alert page from the top 10. Plain BM25 had it at rank 4. |
| `case-102`, a GitLab autoscaler saturation alert | Top score 1.226, below the threshold of 1.51: refused although its runbook is in the corpus. |
| `case-287`, "How do I roll back a failed Spinnaker pipeline deployment?" | Top score 1.653, just above the threshold: answered from unrelated runbooks, by both generators. The corpus never mentions Spinnaker. |
| 16 answerable cases, 11 of them kube-prometheus alerts | The model answered, every step failed a check, and the service refused. |
| `case-226`, `case-253` (model-written questions) | The right page was found but a neighbouring section ranked above the single gold section. Partly a labelling artefact. |

## Tests and CI

```bash
make test    # pytest
make lint    # ruff check + ruff format --check
make gate    # builds a keyword-only index and fails if BM25 recall@5 on dev < 0.90
```

The tests need no model and no network: they use a three-document corpus, a hashing
embedder and a word-overlap reranker, and cover section parsing, incremental
ingestion, FTS query sanitising, the query step, every retrieval mode, the step checks,
the fallback path, the rate limiter, the cache, every service control (auth, limits,
timeout, cache, metrics, request id), the metrics maths, and the consistency of the
shipped corpus and case set.

`.github/workflows/ci.yml` runs lint, the tests and `make gate`. The gate is the
"offline evaluation": it uses BM25 only, so it needs no model download. It guards the
corpus, the section parser, the query step and the labels against regressions; it does
not guard the dense or reranking stages.

## Limitations

* **Not shown to beat the baseline.** See the results: on the held-out split the
  interval for the full pipeline's gain over plain BM25 includes zero.
* **Labels are unreviewed** and partly model-written, as described above. Treat the
  absolute numbers as optimistic.
* **Groundedness is a word-overlap proxy.** It cannot detect a negated or reordered
  instruction. No person and no entailment model has judged whether the steps are correct.
* **The extractive fallback is crude.** It copies list items and lines from code blocks
  and sometimes copies a line that is not a command (seen in a manual test:
  ``Run `Containers:` ``, taken from sample output inside a code block).
* **The refusal threshold is tuned for these two models** and for "the system is never
  named" unanswerables. Problems that are near the corpus but not in it are a harder
  case that this set barely tests.
* **The corpus is a snapshot.** The GitLab pages describe GitLab's own infrastructure;
  their steps apply to that environment only. Images in the pages are not indexed.
* **English only**, Prometheus-style alerts only.
* **Single process.** The rate limiter and cache are in memory, the vector search is
  brute force, and a request that times out leaves its worker thread running to completion.
* **Latency.** Reranking 30 candidates on a CPU takes around a second; a model-written
  answer takes several seconds more. See the tables.

## Unverified

* **Dockerfile and compose.yaml were written but never built or run.** Docker is not
  installed on the development machine.
* **The GitHub Actions workflow has never run.** Its three commands (`ruff`, `pytest`,
  `make gate`) were run locally on macOS with the full dependency set, not on Linux
  with the reduced set the workflow installs.
* **Latency figures were taken while the machine was busy with other work.** They show
  the relative cost of the stages, nothing more.
* **Concurrent load** on the service was not tested.

## Data licences

The code and documentation are MIT (see [LICENSE](LICENSE)). The runbook pages in
`data/corpus/` are third-party work, redistributed unmodified under their own
licences, with each licence file kept next to the pages. Details and commit hashes are
in [data/NOTICE.md](data/NOTICE.md).

| Source | Licence | Retrieved |
|---|---|---|
| [prometheus-operator/runbooks](https://github.com/prometheus-operator/runbooks) | Apache-2.0 | 2026-12-22 |
| [kubernetes/website](https://github.com/kubernetes/website) (`content/en/docs/tasks/debug`) | CC BY 4.0 | 2026-12-22 |
| [gitlab-com/runbooks](https://gitlab.com/gitlab-com/runbooks) (`docs/`, 21 services) | MIT | 2026-12-22 |

Used for evaluation cases only: alert rules from
[kube-prometheus](https://github.com/prometheus-operator/kube-prometheus) (Apache-2.0),
GitLab's runbooks (MIT) and
[awesome-prometheus-alerts](https://github.com/samber/awesome-prometheus-alerts) (CC BY 4.0).

Each licence was read from the repository at the pinned commit. Both hosts (GitHub and GitLab) allowed
`git clone`; no source had to be dropped.

Models, downloaded on first use and not redistributed here: `BAAI/bge-small-en-v1.5`
and `Xenova/ms-marco-MiniLM-L-6-v2` through `fastembed`, `llama3.2:3b` through Ollama.
Check each model's own licence before using it elsewhere.

One Slack webhook address in a GitLab runbook is replaced with a placeholder by the fetch script,
so it is not republished here. The results above were computed before that one-line change.

## Project layout

```
src/runbook_assistant/   the package (see the source tour in EXPLAINED.md)
scripts/fetch_corpus.py  rebuild data/corpus from pinned commits
scripts/build_eval_set.py  build data/eval/cases.jsonl
data/corpus/             499 runbook pages, licences, MANIFEST.json
data/eval/               cases, generated questions, synthetic log excerpts, README
data/sources.json        sources, commits, licences, paths
results/                 evaluation output (JSON per split, per-case files, results.md)
tests/                   pytest
```

## Dependencies

Runtime: `fastapi`, `uvicorn`, `httpx`, `numpy`, `prometheus-client`. Optional
(`models` extra): `fastembed`. Development: `pytest`, `ruff`, `pyyaml` (used only by
the script that builds the case set).
