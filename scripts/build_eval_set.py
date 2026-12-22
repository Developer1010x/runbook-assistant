#!/usr/bin/env python3
"""Build data/eval/cases.jsonl. Run `python scripts/fetch_corpus.py --eval-sources` first.

Five kinds of case, each with a different way of getting its label:

  kube-prometheus    alert rules of kube-prometheus. Gold = the runbook page that the rule's own
                     `runbook_url` annotation points at. The label was set by the upstream maintainers.
  gitlab-rules       alert rules of GitLab's runbooks repository whose `runbook` annotation points at a
                     docs/<service>/alerts page in the corpus. Label set by the upstream maintainers.
  model-question     a question written by a local language model from one sampled section. Gold = that
                     section. Provisional, not human-reviewed.
  absent-system      alert rules from awesome-prometheus-alerts for systems whose name never occurs in
                     the corpus. Expected behaviour: refuse.
  ood-question       questions written for this project about systems absent from the corpus.
                     Expected behaviour: refuse. Provisional, not human-reviewed.

Everything is seeded and deterministic except the model-written questions, which are generated once
(needs Ollama) and stored in data/eval/generated_questions.jsonl; later runs reuse that file.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from runbook_assistant.corpus import Section, iter_corpus  # noqa: E402
from runbook_assistant.text import content_words  # noqa: E402

UP = ROOT / ".cache" / "upstream"
EVAL = ROOT / "data" / "eval"
SEED = 20261222

FAKE = {
    "namespace": "payments",
    "pod": "checkout-7d9f8c6b54-x2x9q",
    "container": "app",
    "cluster": "prod-eu-1",
    "node": "worker-17",
    "instance": "10.0.4.21:9100",
    "job": "node-exporter",
    "device": "/dev/nvme0n1p1",
    "mountpoint": "/var/lib/data",
    "persistentvolumeclaim": "data-orders-db-0",
    "deployment": "checkout",
    "statefulset": "orders-db",
    "daemonset": "log-agent",
    "job_name": "nightly-export",
    "horizontalpodautoscaler": "checkout",
    "env": "gprd",
    "environment": "gprd",
    "stage": "main",
    "fqdn": "db-07.internal.example",
    "type": "patroni",
    "shard": "default",
    "resource": "pods",
    "verb": "LIST",
    "service": "api",
    "integration": "slack",
    "name": "main",
    "controller": "alertmanager",
}
ABSENT_SYSTEMS = {
    # service name in awesome-prometheus-alerts -> keywords that must not occur in the corpus
    "IPMI": ["ipmi"],
    "VMware": ["vmware", "vsphere"],
    "Proxmox VE": ["proxmox"],
    "Memcached": ["memcached"],
    "CouchDB": ["couchdb"],
    "Solr": ["solr"],
    "Pulsar": ["pulsar"],
    "Traefik": ["traefik"],
    "Caddy": ["caddy"],
    "Envoy": ["envoy"],
    "PHP-FPM": ["php-fpm", "fpm"],
    "Apache Flink": ["flink"],
    "Apache Spark": ["apache spark"],
    "Nomad": ["nomad"],
    "Jenkins": ["jenkins"],
    "Spinnaker": ["spinnaker"],
    "Juniper": ["juniper"],
    "Freeswitch": ["freeswitch"],
    "Keycloak": ["keycloak"],
    "WireGuard": ["wireguard"],
    "ZFS": ["zfs"],
    "Longhorn": ["longhorn"],
    "Velero": ["velero"],
    "APC UPS": ["apc ups", "apcupsd"],
    "Karpenter": ["karpenter"],
    "Kyverno": ["kyverno"],
    "FluxCD": ["fluxcd", "flux cd"],
    "Meilisearch": ["meilisearch"],
    "OpenEBS": ["openebs"],
}
PER_ABSENT_SYSTEM = 2
N_MODEL_QUESTIONS = 60

_TEMPLATE = re.compile(r"\{\{(.*?)\}\}", re.S)
_LABEL_REF = re.compile(r"\$labels\.(\w+)")


def h(text: str) -> int:
    return int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")


def fill(template: str, used: dict[str, str]) -> str:
    """Render the Go-template placeholders of an annotation the way a firing alert would show them."""

    def one(match: re.Match[str]) -> str:
        ref = _LABEL_REF.search(match.group(1))
        if ref:
            label = ref.group(1)
            used[label] = FAKE.get(label, f"{label}-1")
            return used[label]
        return "12.4" if "$value" in match.group(1) else ""

    return " ".join(_TEMPLATE.sub(one, template or "").split())


def alert_case(origin: str, rule: dict, gold_doc: str, hide_name: bool, logs: dict[str, str]) -> dict:
    ann = rule.get("annotations") or {}
    used: dict[str, str] = {}
    summary = fill(str(ann.get("summary") or ann.get("title") or ""), used)
    description = fill(str(ann.get("description") or ""), used)
    labels = {k: str(v) for k, v in (rule.get("labels") or {}).items() if "{{" not in str(v)} | used
    return {
        "kind": "alert",
        "origin": origin,
        "form": "described" if hide_name else "named",
        "alert": {
            "name": "" if hide_name else rule["alert"],
            "labels": labels,
            "summary": summary,
            "description": description,
            "log_excerpt": "" if hide_name else logs.get(rule["alert"], ""),
        },
        "upstream_alert": rule["alert"],
        "gold_docs": [gold_doc] if gold_doc else [],
        "gold_sections": [],
        "answerable": bool(gold_doc),
    }


def kube_prometheus_cases(docs: set[str], logs: dict[str, str]) -> list[dict]:
    by_slug = {
        d.split(":", 1)[1].removeprefix("content/runbooks/").removesuffix(".md").lower(): d
        for d in docs
        if d.startswith("prometheus-operator-runbooks:")
    }
    cases, seen = [], set()
    for file in sorted((UP / "kube-prometheus" / "manifests").glob("*-prometheusRule.yaml")):
        for group in yaml.safe_load(file.read_text())["spec"]["groups"]:
            for rule in group["rules"]:
                url = (rule.get("annotations") or {}).get("runbook_url", "")
                slug = url.split("/runbooks/")[-1].lower()
                if "alert" not in rule or slug not in by_slug or rule["alert"] in seen:
                    continue
                seen.add(rule["alert"])
                hide = h("form:" + rule["alert"]) % 2 == 0
                cases.append(alert_case("kube-prometheus", rule, by_slug[slug], hide, logs))
    return cases


def gitlab_cases(docs: set[str]) -> list[dict]:
    rules_dir = UP / "gitlab-runbooks-rules" / "mimir-rules" / "gitlab-gprd"
    cases, seen = [], set()
    for file in sorted(rules_dir.rglob("*.yml")):
        text = file.read_text(errors="replace")
        if "alerts/" not in text:
            continue
        for group in yaml.load(text, Loader=yaml.CSafeLoader).get("groups") or []:
            for rule in group.get("rules") or []:
                runbook = str((rule.get("annotations") or {}).get("runbook", ""))
                if "alert" not in rule or "/alerts/" not in runbook or "{{" in runbook:
                    continue
                doc = f"gitlab-runbooks:docs/{runbook.split('#')[0].strip('/')}.md"
                if doc not in docs or rule["alert"] in seen:
                    continue
                seen.add(rule["alert"])
                hide = h("form:" + rule["alert"]) % 2 == 0
                cases.append(alert_case("gitlab-rules", rule, doc, hide, {}))
    return cases


def camel(name: str) -> str:
    return "".join(w[:1].upper() + w[1:] for w in re.findall(r"[A-Za-z0-9]+", name))


def occurs(keyword: str, corpus_text: str) -> bool:
    """Whole-word match, so `zfs` inside an SSH key fingerprint does not count."""
    return re.search(rf"\b{re.escape(keyword)}\b", corpus_text) is not None


def absent_system_cases(corpus_text: str) -> list[dict]:
    data = yaml.safe_load((UP / "awesome-prometheus-alerts" / "_data" / "rules.yml").read_text())
    cases = []
    for group in data["groups"]:
        for service in group["services"]:
            keywords = ABSENT_SYSTEMS.get(service["name"])
            if not keywords:
                continue
            for kw in keywords:
                if occurs(kw, corpus_text):
                    raise SystemExit(f"{service['name']}: keyword {kw!r} occurs in the corpus; not absent")
            rules = [r for e in service.get("exporters") or [] for r in e.get("rules") or []]
            rules.sort(key=lambda r: h("absent:" + r["name"]))
            for rule in rules[:PER_ABSENT_SYSTEM]:
                shaped = {
                    "alert": camel(rule["name"]),
                    "labels": {"severity": rule.get("severity", "warning")},
                    "annotations": {"summary": rule["name"], "description": rule.get("description", "")},
                }
                case = alert_case("absent-system", shaped, "", False, {})
                case["absent_system"] = service["name"]
                cases.append(case)
    return cases


def ood_cases(corpus_text: str) -> list[dict]:
    cases = []
    for item in json.loads((EVAL / "ood_questions.json").read_text())["questions"]:
        for kw in item["keywords"]:
            if occurs(kw, corpus_text):
                raise SystemExit(f"ood question keyword {kw!r} occurs in the corpus")
        cases.append(
            {
                "kind": "question",
                "origin": "ood-question",
                "question": item["question"],
                "gold_docs": [],
                "gold_sections": [],
                "answerable": False,
            }
        )
    return cases


PROMPT = """You are helping build a test set for a search system over operations runbooks.

Below is one runbook section. Write ONE question that an on-call engineer would type when they have the \
problem this section solves. Rules:
- Name the component and the symptom so the question could only be about this section.
- Use your own words. Do not copy commands, file paths or whole phrases from the section.
- One sentence, ending with a question mark. Output the question only.

Section heading: {heading}

Section text:
{text}
"""


def sample_sections(sections: list[Section], alert_docs: set[str]) -> list[Section]:
    """One section per document, from documents that are not the gold of an alert case."""
    rng = random.Random(SEED)
    by_doc: dict[str, list[Section]] = {}
    for s in sections:
        procedural = "```" in s.text or re.search(r"^\s*(?:[-*]|\d+\.)\s", s.text, re.M)
        if s.source == "prometheus-operator-runbooks" or s.doc_id in alert_docs or "~" in s.id:
            continue
        if 400 <= len(s.text) <= 1400 and procedural and "/alerts/" not in s.path:
            by_doc.setdefault(s.doc_id, []).append(s)
    k8s = sorted(d for d in by_doc if d.startswith("kubernetes-docs:"))
    gitlab = sorted(d for d in by_doc if d.startswith("gitlab-runbooks:"))
    rng.shuffle(k8s)
    rng.shuffle(gitlab)
    # Over-sample: some generations are rejected by the filter below.
    docs = k8s[:15] + gitlab[: (N_MODEL_QUESTIONS * 2 - min(15, len(k8s)))]
    return [rng.choice(by_doc[d]) for d in docs]


def acceptable(question: str) -> bool:
    low = question.lower()
    banned = ("this section", "the section", "the text", "runbook section", "the document", "above")
    return (
        question.endswith("?")
        and 40 <= len(question) <= 260
        and "\n" not in question
        and not any(b in low for b in banned)
    )


def generate_questions(sections: list[Section], host: str, model: str) -> list[dict]:
    import httpx

    out = []
    for section in sections:
        prompt = PROMPT.format(heading=section.heading, text=section.text[:1400])
        reply = httpx.post(
            f"{host}/api/generate",
            json={
                "model": model,
                "prompt": prompt,
                "stream": False,
                "options": {"temperature": 0, "seed": SEED, "num_predict": 80},
            },
            timeout=120,
        )
        reply.raise_for_status()
        question = reply.json()["response"].strip().strip('"')
        out.append(
            {"section_id": section.id, "question": question, "model": model, "accepted": acceptable(question)}
        )
        print(f"  {'ok ' if out[-1]['accepted'] else 'REJ'} {question[:100]}", file=sys.stderr)
    return out


def split_cases(cases: list[dict]) -> None:
    """Half development, half held-out, per origin. Cases that share a gold document stay together."""
    for origin in sorted({c["origin"] for c in cases}):
        groups: dict[str, list[dict]] = {}
        for c in (c for c in cases if c["origin"] == origin):
            key = (c["gold_docs"] or [c.get("absent_system") or c.get("question") or c["upstream_alert"]])[0]
            groups.setdefault(key, []).append(c)
        for n, key in enumerate(sorted(groups, key=lambda k: h(f"split:{k}"))):
            for c in groups[key]:
                c["split"] = "dev" if n % 2 == 0 else "heldout"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--ollama-host", default="http://127.0.0.1:11434")
    ap.add_argument("--model", default="llama3.2:3b")
    args = ap.parse_args()

    sections = list(iter_corpus(ROOT / "data" / "corpus", ROOT / "data" / "sources.json"))
    by_id = {s.id: s for s in sections}
    docs = {s.doc_id for s in sections}
    corpus_text = "\n".join(
        p.read_text(errors="replace") for p in (ROOT / "data" / "corpus").rglob("*.md")
    ).lower()
    logs = {k: v for k, v in json.loads((EVAL / "log_excerpts.json").read_text()).items() if k != "_note"}

    cases = kube_prometheus_cases(docs, logs) + gitlab_cases(docs)
    alert_docs = {d for c in cases for d in c["gold_docs"]}

    generated_file = EVAL / "generated_questions.jsonl"
    if not generated_file.exists():
        generated = generate_questions(sample_sections(sections, alert_docs), args.ollama_host, args.model)
        generated_file.write_text("".join(json.dumps(g) + "\n" for g in generated))
    generated = [json.loads(line) for line in generated_file.read_text().splitlines()]
    kept = [g for g in generated if g["accepted"] and g["section_id"] in by_id][:N_MODEL_QUESTIONS]
    for g in kept:
        gold = by_id[g["section_id"]]
        q_words, s_words = set(content_words(g["question"])), set(content_words(gold.index_text))
        cases.append(
            {
                "kind": "question",
                "origin": "model-question",
                "question": g["question"],
                "gold_docs": [gold.doc_id],
                "gold_sections": [gold.id],
                "answerable": True,
                "question_words_in_gold": round(len(q_words & s_words) / max(len(q_words), 1), 3),
            }
        )

    cases += absent_system_cases(corpus_text) + ood_cases(corpus_text)
    split_cases(cases)
    cases.sort(key=lambda c: (c["origin"], h(json.dumps(c, sort_keys=True))))
    for n, case in enumerate(cases, start=1):
        case["id"] = f"case-{n:03d}"
    (EVAL / "cases.jsonl").write_text("".join(json.dumps(c, sort_keys=True) + "\n" for c in cases))

    counts: dict[tuple[str, str], int] = {}
    for c in cases:
        counts[(c["origin"], c["split"])] = counts.get((c["origin"], c["split"]), 0) + 1
    for key in sorted(counts):
        print(f"{key[0]:18s} {key[1]:8s} {counts[key]}")
    print(f"total {len(cases)}, unanswerable {sum(not c['answerable'] for c in cases)}")


if __name__ == "__main__":
    main()
