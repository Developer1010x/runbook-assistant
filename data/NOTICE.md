# Third-party content in this directory

The runbook documents under `data/corpus/` were not written for this project. They are copied,
unmodified, from the public repositories below, each pinned to one commit, and they keep their
original licences. A copy of each licence is stored next to the documents as
`data/corpus/<source>/LICENSE`. `data/corpus/MANIFEST.json` lists every file with its SHA-256.
`python scripts/fetch_corpus.py` rebuilds the directory from the pinned commits.

All sources were retrieved on 2026-12-22 by cloning the repositories with git.

| Source | Files | Licence | Repository and commit | Paths taken |
|---|---|---|---|---|
| Prometheus Operator runbooks, by the Prometheus Operator authors | 108 | Apache-2.0 | https://github.com/prometheus-operator/runbooks at `a685d14cf5128bb30e2bf935c3983decd772d885` | `content/runbooks/**/*.md` except `_index.md` |
| Kubernetes documentation, by The Kubernetes Authors | 17 | CC BY 4.0 | https://github.com/kubernetes/website at `2ae1bcca04e1993ffb3f3ec6ca77a1b3e48325dd` | `content/en/docs/tasks/debug/**/*.md` except `_index.md` |
| GitLab runbooks, by GitLab, Inc. | 374 | MIT | https://gitlab.com/gitlab-com/runbooks at `a6fbfbe236196589f96f88b9e4dc1b7d00d87ccf` | `docs/<service>/**/*.md` for 21 services (listed in `data/sources.json`) |

The licence of each source was read from the `LICENSE` file at the pinned commit of that
repository, not assumed.

Changes made: none to the files in `data/corpus/`. At indexing time the text is split into sections,
front matter, Hugo shortcodes and HTML comments are removed, and each section is stored with a link
back to its source file at the pinned commit. Answers produced by the service carry that link and
the licence name for every section they cite.

The GitLab runbooks describe GitLab's own infrastructure. They contain internal host names,
dashboard links and team names that are already public in that repository. They are used here as
realistic runbook text, not as instructions that apply to any other system.

## Sources used only to build the evaluation set

These are not redistributed as documents. Alert names, labels and annotation text taken from them
appear inside `data/eval/cases.jsonl`.

| Source | Licence | Repository and commit | What is used |
|---|---|---|---|
| kube-prometheus, by the kube-prometheus authors | Apache-2.0 | https://github.com/prometheus-operator/kube-prometheus at `54a465834112664de359c82a1c5d117a580dc97e` | alert rules in `manifests/*-prometheusRule.yaml`: name, labels, summary, description, `runbook_url` |
| GitLab runbooks, by GitLab, Inc. | MIT | https://gitlab.com/gitlab-com/runbooks at `a6fbfbe236196589f96f88b9e4dc1b7d00d87ccf` | alert rules in `mimir-rules/gitlab-gprd/`: name, labels, title, description, `runbook` |
| awesome-prometheus-alerts, by Samuel Berthe and contributors | CC BY 4.0 (rules and content; the repository's code is under a separate licence) | https://github.com/samber/awesome-prometheus-alerts at `2f8c4f305d4aff226a76b6616051ad50e1a74aef` | alert rules in `_data/rules.yml`: name, description, severity |

Template placeholders in the annotation text (for example `{{ $labels.pod }}`) were replaced with
made-up values so that each case reads like a firing alert.
