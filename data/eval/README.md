# Evaluation cases

`cases.jsonl` holds 298 cases, built by `scripts/build_eval_set.py`. Each case is an alert or a
question, the runbook document(s) or section that should be retrieved for it, and whether the
corpus can answer it at all.

| origin | cases | dev / held-out | what is asked | where the label comes from |
|---|---|---|---|---|
| `kube-prometheus` | 97 | 49 / 48 | an alert rule of kube-prometheus, rendered like a firing alert | the rule's own `runbook_url` annotation, set by the upstream maintainers |
| `gitlab-rules` | 67 | 32 / 35 | an alert rule of GitLab's runbooks repository | the rule's own `runbook` annotation, set by the upstream maintainers |
| `model-question` | 60 | 30 / 30 | a question written by `llama3.2:3b` from one sampled section | the sampled section. **Provisional, not human-reviewed** |
| `absent-system` | 58 | 30 / 28 | an alert rule from awesome-prometheus-alerts for a system the corpus never names | unanswerable by construction (keyword check) |
| `ood-question` | 16 | 8 / 8 | a question written for this project about a system the corpus never names | unanswerable by construction (keyword check). **Provisional, not human-reviewed** |

224 cases are answerable and 74 are not.

## How each kind was made

**Upstream alerts (164 cases).** The alert name, labels, summary and description are copied from
the rule. Go-template placeholders such as `{{ $labels.pod }}` are replaced with made-up values
(`checkout-7d9f8c6b54-x2x9q`, `payments`, ...). The gold label is every section of the runbook page
that the rule itself links to. Nobody on this project chose these labels, which is their value: the
query text (rule annotations) and the document (runbook page) were written separately upstream.
Rules whose link points to a page that does not exist at the pinned commit are left out.

Each alert appears once, in one of two forms chosen by a hash of its name:

* `named` (86 cases): the alert name is present. For kube-prometheus this is easy for keyword
  search, because the runbook title is the alert name.
* `described` (78 cases): the name is withheld, leaving the summary, description and labels.
  This stands in for an alert whose local name differs from the upstream runbook's.

13 of the named kube-prometheus cases carry a log excerpt from `log_excerpts.json`. Those
excerpts are synthetic: written for this project, not captured from a cluster.

**Model-written questions (60 cases).** One section was sampled from each of 120 documents that
are not the gold of any alert case (15 from the Kubernetes pages, the rest from GitLab), and
`llama3.2:3b` was asked for one question that the section answers
(`generated_questions.jsonl` keeps all 120 outputs; a rule filter accepted all of them and the
first 60 are used). The gold label is that one section.

**Absent systems (58 cases).** Two alert rules each for 29 systems (ZFS, Jenkins, Memcached, ...)
whose names do not occur as a word anywhere in the corpus; the build script fails if one does.

**Out-of-domain questions (16 cases).** Listed in `ood_questions.json` with the same keyword check.

## Known weaknesses of these labels

* **Leakage in the model-written questions.** The model saw the gold section while writing the
  question, so the question reuses its vocabulary: on average 64% of a question's content words
  occur in its gold section (`question_words_in_gold`, range 0.30 to 1.00). That favours keyword
  search and makes these cases easier than real questions. The same model family is later used
  as the answer generator, which could also flatter the answer metrics. Many of the questions
  are phrased as yes/no questions, which is not how people ask.
* **One gold section per model-written question.** Other sections may answer the question
  equally well and are counted as misses.
* **Document-level gold for alerts.** Any section of the linked page counts as relevant, including
  its "Meaning" section, which names the problem but gives no steps.
* **"Unanswerable" means "the system is never named"**, not "a human confirmed nothing in the
  corpus helps". A generic disk or network runbook could still be partly useful for some of them.
* **The described form is simulated** by deleting the name. Real renamed alerts would differ more.
* **GitLab's rule descriptions are long and written by the same team as the pages they link to**,
  so those cases are easier than a terse alert from another organisation would be.
* Nobody has reviewed any case by hand.

## Split

Half of each origin goes to `dev` and half to `heldout`, decided by a hash of the gold document
(or of the system name for unanswerable cases). Cases that share a gold document always land in
the same split; a test checks this. All tuning uses `dev` only.
