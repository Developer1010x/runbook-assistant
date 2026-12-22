"""The query step: turn an alert (name, labels, annotations, log excerpt) into search queries.

Rule-based and deterministic. An alert payload is mostly noise for retrieval: pod
hashes, namespaces, timestamps and IP addresses identify the instance, not the
problem. This module keeps the words that name the problem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .text import split_camel

# Labels whose values identify one instance rather than the kind of problem.
INSTANCE_LABELS = frozenset(
    """namespace pod instance node container cluster env environment region zone stage tier shard fqdn
    hostname host endpoint uid pod_ip ip device mountpoint persistentvolumeclaim deployment statefulset
    daemonset job_name replicaset horizontalpodautoscaler team pager severity prometheus monitor
    alertstate rules_domain""".split()
)
# Labels whose values usually describe the problem or the component.
PROBLEM_LABELS = ("job", "service", "component", "type", "reason", "condition", "phase", "resource", "verb")

_ERROR_WORDS = re.compile(
    r"error|fail|fatal|panic|exception|timeout|timed out|refused|denied|forbidden|unauthorized|oom|killed|"
    r"backoff|back-off|exceeded|unavailable|unreachable|cannot|could not|unable|invalid|expired|corrupt|"
    r"no space|too many|rejected|crash|evict|not ready|notready|lost|stale|lag|slow",
    re.I,
)
_NOISE = [
    (re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?"), " "),
    (re.compile(r"\b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?\b"), " "),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), " "),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}(?::\d+)?\b"), " "),
    (re.compile(r"\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b", re.I), " "),
    (re.compile(r"\b([a-z][a-z0-9]*(?:-[a-z][a-z0-9]*)*)-[a-z0-9]{8,10}-[a-z0-9]{5}\b"), r"\1"),  # pod names
    (re.compile(r"\b\d{5,}\b"), " "),
    (re.compile(r"\b(?:level|ts|time|caller|logger|msg|pid|tid)="), " "),
    (re.compile(r"\s+"), " "),
]


@dataclass(frozen=True)
class Alert:
    name: str
    labels: dict[str, str] = field(default_factory=dict)
    summary: str = ""
    description: str = ""
    log_excerpt: str = ""


@dataclass(frozen=True)
class SearchPlan:
    """`queries` feed the retrievers; `rerank_query` is the one sentence the cross-encoder reads."""

    queries: tuple[str, ...]
    rerank_query: str
    raw: str  # the unprocessed text, used by the plain BM25 baseline


def clean_log_line(line: str) -> str:
    for pattern, repl in _NOISE:
        line = pattern.sub(repl, line)
    return line.strip(" \t-:|[]")


def log_signature(excerpt: str, max_lines: int = 3) -> list[str]:
    """The most informative distinct lines: error-looking lines first, then the rest."""
    cleaned = list(
        dict.fromkeys(c for c in (clean_log_line(ln) for ln in excerpt.splitlines()) if len(c) > 8)
    )
    errors = [c for c in cleaned if _ERROR_WORDS.search(c)]
    rest = [c for c in cleaned if c not in errors]
    return [line[:240] for line in (errors + rest)[:max_lines]]


def _strip_values(text: str, labels: dict[str, str]) -> str:
    """Remove instance-specific label values (pod names, namespaces) from annotation text."""
    for key, value in labels.items():
        if key in INSTANCE_LABELS and len(value) > 2:
            text = text.replace(value, " ")
    return re.sub(r"\s+", " ", text).strip()


def plan_question(question: str) -> SearchPlan:
    q = " ".join(question.split())
    return SearchPlan(queries=(q,), rerank_query=q, raw=q)


def plan_alert(alert: Alert) -> SearchPlan:
    name_words = split_camel(alert.name)
    summary = _strip_values(alert.summary, alert.labels)
    description = _strip_values(alert.description, alert.labels)
    context = " ".join(alert.labels[k] for k in PROBLEM_LABELS if alert.labels.get(k))
    logs = log_signature(alert.log_excerpt)

    queries = [
        " ".join(p for p in (alert.name, name_words, summary, context) if p),
        description,
        " ".join(logs),
    ]
    queries = [q for q in queries if q]

    sentence = " ".join(p for p in (f"{name_words}." if name_words else "", summary, description) if p)
    if logs:
        sentence += f" Log: {logs[0]}"

    label_text = " ".join(f"{k}={v}" for k, v in sorted(alert.labels.items()))
    raw = " ".join(
        p for p in (alert.name, label_text, alert.summary, alert.description, alert.log_excerpt) if p
    )
    return SearchPlan(queries=tuple(queries), rerank_query=sentence[:1000], raw=" ".join(raw.split()))
