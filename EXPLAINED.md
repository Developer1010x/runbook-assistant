# EXPLAINED: how this project works and why

A teaching walkthrough of `runbook-assistant`. Read it top to bottom once, then use the
source tour in section 4 as a map while reading the code. Measured numbers live in the
README; this file explains the design and does not repeat them.

---

## 1. The problem, in one paragraph

An alert fires at night. Somewhere in a few hundred runbook pages there is a section that
says what to check and what to run. The on-call engineer has an alert name, some labels
and a few log lines. This service takes that payload (or a plain question), finds the
runbook sections that apply, and returns numbered steps, each one pointing at the
section it came from. If no runbook covers the problem, it says so. A wrong step during
an incident costs more than no step, so most of the design is about **not answering
when the evidence is missing**.

```
alert or question ─► query step ─► BM25 + dense ─► fuse ─► rerank ─► gate ─► generate ─► check ─► steps [citations]
                                                                      │                    │
                                                                      └── refuse ◄─────────┘
```

---

## 2. Why each component exists

### 2.1 Sections, not fixed windows

Runbooks are already cut into units of meaning by their headings: Meaning, Impact,
Diagnosis, Mitigation. `corpus.py` keeps those units. A section is the text under one
heading; its id is `source:path#heading-slug`, which is also (nearly) the anchor of the
page on GitHub or GitLab, so a citation is a working link.

Three details matter:

* **Heading path as context.** The section "Mitigation" of `KubePodCrashLooping.md`
  never repeats the alert name. It is indexed as
  `Kube Pod Crash Looping > KubePodCrashLooping > Mitigation`, so the name can match.
* **Long sections are cut at blank lines**, never inside a code block, into parts of at
  most about 1,400 characters (`#slug`, `#slug~1`, ...). Embedding models and
  cross-encoders read 512 tokens at most; text beyond that would be ignored silently.
* **Headings inside code fences are not headings.** A shell comment `# restart` in a
  fenced block would otherwise start a new section.

### 2.2 Stable ids and incremental ingestion

Re-embedding everything on every change is the expensive part of ingestion. Each
section has a content hash (SHA-256 of all its fields). `store.sync` compares ids and
hashes with what is in the database:

| id in index | id in corpus | hash | action |
|---|---|---|---|
| no | yes | | insert, embed |
| yes | yes | same | nothing |
| yes | yes | different | update row and FTS entry, delete the vector, embed again |
| yes | no | | delete row, FTS entry and vector |

Vectors are keyed by embedding model name, so switching the model embeds everything
once and cannot mix two vector spaces in one search.

### 2.3 One SQLite file as the index

The index is a single SQLite database with three parts: a `sections` table, an FTS5
virtual table for keyword search with BM25 ranking, and an `embeddings` table of
float32 blobs. At start-up the vectors are read into one NumPy matrix and dense search
is a matrix-vector product.

Why not Postgres with pgvector? It would be the natural choice with a database server
already in place, and it scales further. Here it would add a server to run for a few
thousand rows, and Docker is not installed on the development machine, so it could not
have been tested. SQLite ships with Python and the whole index is one file that can be
baked into a container image.

Why not a vector index (HNSW)? Approximate indexes trade recall for speed. With a few
thousand vectors of 384 numbers the exact product is one small matrix multiplication,
and embedding the query costs far more than the search.

### 2.4 The query step

An alert payload is mostly noise for search:

```
KubePodCrashLooping  namespace=payments pod=checkout-7d9f8c6b54-x2x9q severity=warning
2026-11-03T09:14:22.118Z Warning BackOff pod/checkout-7d9f8c6b54-x2x9q Back-off restarting failed container ...
```

The pod hash, the namespace, the timestamp and the UUID identify *this instance*; none
of them is in any runbook. `query.py` builds up to three search queries:

1. the alert name, the name split into words (`Kube Pod Crash Looping`), the summary,
   and the values of problem-describing labels (`job`, `reason`, ...);
2. the description, with the values of instance labels (`pod`, `namespace`, ...) removed;
3. a **log signature**: the log lines with timestamps, addresses, ids and pod-hash
   suffixes stripped, error-looking lines first, at most three.

Each query goes to both retrievers and all the rankings are fused. This is rule-based
on purpose: it is deterministic, costs nothing, and can be unit-tested. A model-written
query rewrite is the obvious next experiment; it is not implemented.

The evaluation includes a `bm25_raw` mode that skips this step and searches with the
whole payload as one string. That is the "plain BM25 baseline", and comparing it with
`bm25` isolates what the query step contributes.

### 2.5 BM25, dense, fusion, rerank

* **BM25 (FTS5)** scores a section by the query words it contains, weighted by rarity.
  It is exact on names: `etcdNoLeader`, `pgbouncer`, `CrashLoopBackOff`. Headings get
  twice the weight of body text.
* **Dense retrieval** embeds the query and every section with `BAAI/bge-small-en-v1.5`
  (384 dimensions) and ranks by cosine similarity. It can match "pod keeps restarting"
  with "crash loop" when no word is shared.
* **Reciprocal rank fusion** merges the rankings using ranks only, because BM25 scores
  and cosine similarities are on different scales.
* **Cross-encoder reranking** (`ms-marco-MiniLM-L-6-v2`) reads the query and each of the
  top 30 fused candidates *together* and scores the pair. It is the most accurate stage
  and by far the slowest, which is why it only sees 30 candidates.

Both models run through ONNX Runtime (the `fastembed` package), not PyTorch. That keeps
the service's dependencies small; the trade-off is a narrower choice of models.

### 2.6 Refusal: two gates

**Gate 1, before generation.** The cross-encoder's score for the best section is a
measure of "does anything here match". If it is below a threshold, the service refuses
with `low_retrieval_score` and never calls the model. The threshold is the value that
maximises refusal F1 on the development split, and a test fails if the default in
`config.py` drifts from the tuned value in `results/tuning.json`.

**Gate 2, after generation.** The model may also answer `NOT_COVERED`. And every step
it writes is checked (next section); if no step survives, the answer is a refusal with
reason `ungrounded`.

### 2.7 Generation and the three checks

The model (`llama3.2:3b` through Ollama, temperature 0) sees the top five sections
numbered `[1]` to `[5]` and must end each step with the number of its source. Small
numbers are used instead of the long section ids because a small model copies `[2]`
reliably and mangles long strings. `generate.check_steps` then keeps a step only if:

1. **it cites a section that was retrieved.** `[7]` with five sections is discarded.
2. **every command in backticks occurs verbatim in a cited section.** Invented flags and
   invented tool names are the dangerous kind of hallucination in a runbook, and the
   words of a made-up command (`gitaly-concurrency-queue`) can all be present in the
   section, so a word-overlap test alone lets them through. This rule is strict: a
   correct command with a renamed placeholder is dropped too.
3. **at least half of its content words occur in the cited sections** (after crude
   stemming). This is a cheap proxy for "the section says this". It is not entailment:
   it cannot tell "restart the primary" from "do not restart the primary".

The **extractive fallback** uses no model: it copies list items and code lines from the
top sections, preferring sections whose heading looks procedural. It goes through the
same checks. It is what the service returns when Ollama is down, and what the tests and
CI run, so the whole request path is testable with no model at all.

### 2.8 The service

`service.py` is a FastAPI app built by a factory (`create_app`), so tests construct it
with a tiny index and no models.

| Concern | How |
|---|---|
| Authentication | `X-API-Key` compared in constant time against `RUNBOOK_API_KEYS`. The app refuses to start with no key configured. No key is in the code. |
| Rate limit | token bucket per key, in memory |
| Input limits | field lengths in the Pydantic models, unknown fields rejected, body size capped in a middleware |
| Timeouts | one for the model call, one for the whole request (HTTP 504) |
| Cache | LRU with expiry, keyed by the request, the mode, the generator and the **index version**, so an ingest invalidates it. Degraded (fallback) answers are not cached. |
| Logs | one JSON object per line with a request id, taken from `X-Request-ID` if well-formed, otherwise generated, and echoed in the response |
| Metrics | Prometheus counters and a latency histogram on `/metrics`: requests, answers by outcome and generator, cache hits, model fallbacks, rate-limit rejections |
| Health | `/healthz` (process alive) and `/readyz` (index loaded and non-empty) |

The rate limiter and the cache live in the process. That is correct for one worker and
wrong for several; a shared store such as Redis would be the fix.

---

## 3. The maths

### 3.1 BM25

For a query with terms `t` and a section `d`:

```
score(d) = Σ_t  IDF(t) · tf(t,d)·(k1+1) / ( tf(t,d) + k1·(1 − b + b·|d|/avgdl) )
```

`tf` is how often the term occurs in the section, `IDF` is larger for rarer terms, `k1`
controls how fast repeats stop counting and `b` how strongly long sections are
penalised. SQLite's FTS5 uses k1 = 1.2 and b = 0.75 and lets each column have a weight
(heading 2.0, text 1.0 here). FTS5 returns the score negated so that smaller is better;
the code flips the sign.

### 3.2 Cosine similarity

Vectors are normalised to length 1 at write time, so cosine similarity is a dot product
and scoring the whole index is `matrix @ query_vector`.

### 3.3 Reciprocal rank fusion

```
RRF(d) = Σ_rankings  1 / (k + rank_of_d_in_that_ranking)        k = 60
```

A section ranked 1st by BM25 and 3rd by the dense retriever gets 1/61 + 1/63. A section
missing from a ranking contributes nothing from it. With three queries and two
retrievers there are up to six rankings in the sum.

### 3.4 Retrieval metrics

Relevance is binary. For each case, look at the top 10 sections:

* **recall@k** here means: is at least one gold section in the top k (also called hit
  rate). With one gold section it is ordinary recall.
* **MRR@10**: 1/rank of the first gold section, 0 if none in the top 10, averaged.
* **nDCG@10**: each gold section at rank r adds 1/log2(r+1); the sum is divided by the
  best possible sum given how many gold sections exist. An alert whose runbook page has
  four sections only reaches 1.0 if all four are at the top.

Intervals are 95% percentile bootstrap intervals over cases (2,000 resamples, fixed
seed). The difference from the baseline is bootstrapped on **paired** per-case
differences, which is tighter than comparing two separate intervals.

### 3.5 Answer metrics

* **Refusal precision**: of the cases the system refused, the share that were truly
  unanswerable. **Refusal recall**: of the unanswerable cases, the share refused.
* **Citation precision**: of all citations in answers to answerable cases, the share
  that point at a gold section.
* **Citations inside the retrieved set**: 1.0 by construction, because the check removes
  anything else. The table also reports how many citations the check had to remove.
* **Groundedness proxy**: the mean word support of the kept steps (2.7, rule 3). It is
  measured on steps that already passed a 0.5 threshold, so it cannot be below 0.5; read
  it together with the count of dropped steps.

None of these says whether the steps would *fix the problem*. That needs a person who
knows the system.

---

## 4. Guided tour of the source

All code is in `src/runbook_assistant/`. Read it in this order.

| File | What it does | Things to notice |
|---|---|---|
| `text.py` | Tokens, stopwords, CamelCase splitting, a crude stemmer. | The stemmer is used only by the support check. The index uses SQLite's Porter stemmer. |
| `corpus.py` | Markdown file to `Section` objects with stable ids, source URL and licence. | Front matter, Hugo shortcodes and HTML comments are removed. Repeated headings get `-1`, `-2` like GitHub anchors. |
| `store.py` | The SQLite schema, `sync` (incremental), BM25 search, vector load. | `fts_query` quotes every term, so user input can never be parsed as FTS5 syntax. All SQL is parameterised. A version counter changes on every write. |
| `embed.py` | `FastEmbedder`, `FastReranker`, and `HashEmbedder`. | Model imports are inside the constructors, so tests and CI never import ONNX Runtime. `HashEmbedder` is a deterministic stand-in, not a semantic model. |
| `ingest.py` | Corpus to index, about 15 lines. | Embeds only the sections that have no vector for the current model. |
| `query.py` | `plan_alert`, `plan_question`, log cleaning. | Returns `queries` (for retrieval), `rerank_query` (one sentence for the cross-encoder) and `raw` (for the baseline). |
| `retrieve.py` | The five modes and RRF. | `available_modes` depends on which models are loaded; the service degrades to BM25 instead of failing. |
| `generate.py` | Prompt, Ollama call, extractive fallback, `parse_steps`, `check_steps`. | A model error becomes a fallback with a recorded reason, never an exception to the caller. |
| `pipeline.py` | Wires store, retriever and generator; times both stages. | The refusal threshold is applied only in `hybrid_rerank`, because it is a cross-encoder logit. |
| `limits.py` | Token-bucket rate limiter and TTL cache. | Both take a clock function, so tests control time. |
| `service.py` | FastAPI app factory, auth, middleware, metrics, JSON logs. | The body-size check also covers uploads that declare no length. |
| `evaluate.py` | Metrics, threshold tuning, held-out guard, report writer, CI gate. | The held-out split refuses to be scored twice without an explicit flag and records the run count. |
| `cli.py` | `ingest`, `ask`, `alert`, `serve`, `eval`. | |

`scripts/fetch_corpus.py` rebuilds the corpus from pinned commits.
`scripts/build_eval_set.py` builds the case set.

---

## 5. Design trade-offs, and what I would change

* **Rule-based query step.** Predictable and free, but the label lists are hand-picked
  for Prometheus-style alerts. Another alerting system would need its own lists.
* **Document-level gold for alerts.** The upstream rule links to a page, not a section,
  so any section of the page counts. Section-level labels made by people who run these
  systems would be a better test.
* **The support check is lexical.** A natural-language-inference model as a second
  opinion would catch negations and wrong objects. It was left out to keep the service
  to two small models.
* **The verbatim-command rule is strict.** It drops true steps whose command was
  reformatted. For incident response that is the right side to err on; a
  placeholder-aware comparison would recover some of them.
* **One threshold for refusal.** A single cut on one score is easy to explain and to
  tune. A small classifier over several signals (top score, gap to the second, BM25 and
  dense agreement) would likely separate better and need more labelled data.
* **A small local model (`llama3.2:3b`).** It runs on a laptop; the README reports how
  many of its steps the checks had to drop. A larger model would write better steps; the checks do not
  depend on which model writes them.
* **Brute-force vectors and in-process limits.** Right for one process and thousands of
  sections. Past that: pgvector or another ANN index, and Redis for the limiter and cache.
* **Exact-match cache.** Two alerts that differ only in pod name miss the cache. Keying
  on the query plan instead of the raw payload would fix that.
* **No feedback loop.** The service does not record whether a suggested step helped.

---

## 6. Interview questions

**1. How does the system avoid making things up?**
In layers. Retrieval must find something that scores above a tuned threshold, or the
service refuses before any model runs. The model is told to answer only from numbered
sections and may decline. Then every step is checked in code: its citation must be in
the retrieved set, its commands must occur verbatim in the cited section, and half its
words must be there. Steps that fail are dropped; if none is left, the answer is a
refusal. The model is never trusted to police itself.

**2. Why is refusal measured with both precision and recall?**
Because either one alone can be gamed. Refuse everything and recall is 1.0. Refuse only
the obvious case and precision is 1.0. Low precision means the assistant stays silent
when a runbook exists; low recall means it invents steps for a system it knows nothing
about. Which is worse depends on the use; here the threshold maximises F1 on the
development split and both numbers are reported.

**3. How were the evaluation labels made, and can they be trusted?**
Four ways, kept apart in the results. Upstream alert rules carry a link to their own
runbook page; that link is the label, set by the maintainers and independent of this
project. Questions over other pages were written by a local model from the gold
section, so they leak its vocabulary and are marked provisional. Unanswerable alerts
are real rules for systems whose names never occur in the corpus, checked by the build
script. A few out-of-domain questions were written for the project. Nobody reviewed
the cases by hand, and the README says so.

**4. What is leakage in a model-written test set?**
The model writes the question while looking at the answer passage, so the question
shares its words. Keyword search then looks better than it would on real questions,
and so does any method tuned on such data. Here the share of question words found in
the gold section is stored for every such case so the effect can be seen.

**5. Why a development split and a held-out split for a system with no training?**
There are still choices fitted to data: the refusal threshold above all, and every
prompt or parsing decision made after looking at outputs. Those were made on the
development split. The held-out split was scored afterwards. Cases that share a gold
document are kept in the same split, so a document seen during tuning does not also
appear in the test.

**6. BM25 was nearly as good as the full pipeline. Why keep the rest?**
Start with what was measured: on the held-out split the gain of the full pipeline over
plain BM25 has a confidence interval that includes zero, so the honest claim is "not
shown to be better", at several hundred times the latency. Runbook titles are alert
names, and BM25 is very good at names. Two reasons remain for the heavier stages. The
per-kind table shows the reranker's gains on the alert cases. And the refusal gate
needs a score that means the same thing across queries; a cross-encoder logit does, a
BM25 score does not. A fair reading is that a deployment with tight latency could run
BM25 only and lose little retrieval quality, but would need another refusal signal.

**7. Why reciprocal rank fusion instead of adding scores?**
BM25 scores are unbounded and depend on the query; cosine similarities sit in a narrow
band. Normalising them needs tuning and is sensitive to outliers. RRF uses only ranks,
has one parameter that rarely needs changing, and handles any number of rankings, which
matters here because one alert produces up to six.

**8. How do you turn an alert into a search query?**
Keep what names the problem, drop what names the instance. Split the CamelCase name
into words. Use the summary and description with pod names and namespaces removed. From
the logs keep a signature: strip timestamps, addresses and ids, put error lines first.
Send each as its own query and fuse the results.

**9. What makes this a service and not a script?**
Authentication with keys from the environment, a per-key rate limit, input size limits,
timeouts on the model call and on the request, a cache that is invalidated when the
index changes, structured logs with a request id, Prometheus metrics, liveness and
readiness endpoints, a degraded mode when the model is down, and tests for each of
these. What it does not have: real traffic, a deployment, or an on-call history. It is
a project.

**10. The model server is down. What happens to a request?**
The Ollama call raises, `generate.answer` catches it, records the reason, and returns
the extractive answer built from the same retrieved sections, through the same checks.
The response says `generator: extractive` with a `fallback_reason`, a counter on
`/metrics` goes up, and the degraded answer is not cached. If the embedding or
reranking model is missing, the retriever offers fewer modes and the service runs on
BM25.

**11. How does incremental ingestion work, and what could go wrong?**
Ids come from the file path and heading; a content hash detects change. New, changed
and removed sections are handled separately and only new or changed ones are embedded.
What can go wrong: renaming a heading changes the id, which shows up as a delete plus
an insert (correct, but it re-embeds); and changing the chunking rules changes many
ids at once. Vectors are keyed by model name so a model switch cannot mix spaces.

**12. How would you scale it?**
Move the index to Postgres with pgvector or to a search engine, so several service
replicas share it. Move the rate limiter and cache to Redis. Serve the embedding and
reranking models from a batching inference server. Keep the evaluation as a gate in CI
so an index or model change that lowers retrieval quality fails the build, which this
repository already does in a small offline form.

**13. What is the weakest part of the evaluation?**
Answer quality. Citation precision and the support score say that the steps come from
the right pages and use their words. They do not say the steps are the right ones, in
the right order, for this alert. That needs review by someone who operates the system,
and it has not been done.
