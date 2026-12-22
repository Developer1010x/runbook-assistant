"""Evaluation: retrieval metrics per mode, answer metrics, refusal metrics, on a labelled case set.

    runbook-assistant eval --split dev                 # retrieval + extractive answers, tunes the threshold
    runbook-assistant eval --split heldout             # scored with the threshold tuned on dev
    runbook-assistant eval --split heldout --llm ollama --answers-only
    runbook-assistant eval --report                    # results/results.md from the JSON files
    runbook-assistant eval --gate 0.80                 # offline CI gate: BM25 recall@5 on dev

The held-out split is written once: a second run refuses unless --rerun-heldout is given, and the
number of runs is recorded in the output file.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import statistics
import time
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from .config import ROOT, Settings
from .corpus import Section
from .generate import answer
from .pipeline import Pipeline
from .query import Alert, SearchPlan, plan_alert, plan_question
from .retrieve import MODES, Hit

CASES = ROOT / "data" / "eval" / "cases.jsonl"
RESULTS = ROOT / "results"
KS = (1, 3, 5, 10)
DEPTH = 10
ANSWER_MODE = "hybrid_rerank"


def load_cases(split: str | None, path: Path = CASES) -> list[dict]:
    cases = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    return [c for c in cases if split is None or c["split"] == split]


def plan_for(case: dict) -> SearchPlan:
    return plan_alert(Alert(**case["alert"])) if case["kind"] == "alert" else plan_question(case["question"])


def is_relevant(case: dict, section: Section) -> bool:
    """Section-level gold if the case has it, otherwise any section of a gold document."""
    if case["gold_sections"]:
        return section.id.split("~")[0] in case["gold_sections"]
    return section.doc_id in case["gold_docs"]


# ---- ranking metrics (binary relevance) -------------------------------------


def hit_at(rels: list[bool], k: int) -> float:
    return 1.0 if any(rels[:k]) else 0.0


def reciprocal_rank(rels: list[bool], k: int = DEPTH) -> float:
    for rank, rel in enumerate(rels[:k], start=1):
        if rel:
            return 1.0 / rank
    return 0.0


def ndcg(rels: list[bool], n_relevant: int, k: int = DEPTH) -> float:
    dcg = sum(1.0 / math.log2(rank + 1) for rank, rel in enumerate(rels[:k], start=1) if rel)
    ideal = sum(1.0 / math.log2(rank + 1) for rank in range(1, min(n_relevant, k) + 1))
    return dcg / ideal if ideal else 0.0


def bootstrap_ci(values: list[float], seed: int = 0, rounds: int = 2000) -> tuple[float, float]:
    """95% percentile bootstrap interval of the mean."""
    if not values:
        return (0.0, 0.0)
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choices(values, k=n)) / n for _ in range(rounds))
    return (means[int(0.025 * rounds)], means[int(0.975 * rounds) - 1])


def mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


# ---- retrieval --------------------------------------------------------------

_SEARCHED: dict[tuple[str, str], list[Hit]] = {}


def run_retrieval(pipeline: Pipeline, cases: list[dict], modes: list[str]) -> tuple[dict, dict]:
    """Per-mode metrics over the answerable cases, plus the per-case rows they were computed from."""
    sections = pipeline.retriever.store.all_sections()
    answerable = [c for c in cases if c["answerable"]]
    n_relevant = {c["id"]: sum(is_relevant(c, s) for s in sections) for c in answerable}
    summary: dict = {}
    rows: dict = {}
    for mode in modes:
        per_case = []
        latencies = []
        for case in answerable:
            start = time.perf_counter()
            hits = pipeline.retriever.search(plan_for(case), mode, DEPTH)
            latencies.append((time.perf_counter() - start) * 1000)
            _SEARCHED[(case["id"], mode)] = hits
            rels = [is_relevant(case, h.section) for h in hits]
            per_case.append(
                {
                    "id": case["id"],
                    "stratum": stratum(case),
                    **{f"recall@{k}": hit_at(rels, k) for k in KS},
                    "mrr@10": reciprocal_rank(rels),
                    "ndcg@10": ndcg(rels, n_relevant[case["id"]]),
                    "top": [h.section.id for h in hits[:3]],
                }
            )
        rows[mode] = per_case
        summary[mode] = {
            "n": len(per_case),
            **{
                m: round(mean([r[m] for r in per_case]), 4)
                for m in [f"recall@{k}" for k in KS] + ["mrr@10", "ndcg@10"]
            },
            "mrr@10_ci95": [round(x, 4) for x in bootstrap_ci([r["mrr@10"] for r in per_case])],
            "recall@5_ci95": [round(x, 4) for x in bootstrap_ci([r["recall@5"] for r in per_case])],
            "p50_ms": round(statistics.median(latencies), 1),
            "by_stratum": {
                name: {
                    "n": len(group),
                    "recall@5": round(mean([r["recall@5"] for r in group]), 4),
                    "mrr@10": round(mean([r["mrr@10"] for r in group]), 4),
                }
                for name, group in sorted(group_by(per_case, "stratum").items())
            },
        }
    if "bm25_raw" in rows:
        base = {r["id"]: r["mrr@10"] for r in rows["bm25_raw"]}
        for mode in modes:
            diffs = [r["mrr@10"] - base[r["id"]] for r in rows[mode]]
            summary[mode]["mrr@10_minus_bm25_raw"] = round(mean(diffs), 4)
            summary[mode]["mrr@10_minus_bm25_raw_ci95"] = [round(x, 4) for x in bootstrap_ci(diffs)]
    return summary, rows


def stratum(case: dict) -> str:
    return f"{case['origin']}/{case['form']}" if case["kind"] == "alert" else case["origin"]


def group_by(rows: list[dict], key: str) -> dict[str, list[dict]]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        groups[row[key]].append(row)
    return groups


# ---- answers ----------------------------------------------------------------


def retrieve_for_answers(pipeline: Pipeline, cases: list[dict], mode: str) -> dict[str, list[Hit]]:
    """Top-k hits per case. Reuses the rankings of the retrieval pass (top-k is a prefix of top-10)."""
    k = pipeline.settings.top_k
    return {
        c["id"]: (_SEARCHED.get((c["id"], mode)) or pipeline.retriever.search(plan_for(c), mode, DEPTH))[:k]
        for c in cases
    }


def tune_threshold(cases: list[dict], hits: dict[str, list[Hit]]) -> dict:
    """Pick the refusal threshold on the top reranker score that maximises refusal F1 on these cases."""
    scored = [(hits[c["id"]][0].score if hits[c["id"]] else -99.0, c["answerable"]) for c in cases]
    candidates = sorted({round(s, 2) for s, _ in scored})
    best = {"threshold": candidates[0], "f1": -1.0}
    best_f1 = -1.0
    curve = []
    for t in candidates:
        tp = sum(1 for s, ans in scored if s < t and not ans)
        fp = sum(1 for s, ans in scored if s < t and ans)
        fn = sum(1 for s, ans in scored if s >= t and not ans)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
        curve.append(
            {"threshold": t, "precision": round(precision, 4), "recall": round(recall, 4), "f1": round(f1, 4)}
        )
        if f1 > best_f1:
            best_f1 = f1
            best = {
                "threshold": t,
                "f1": round(f1, 4),
                "precision": round(precision, 4),
                "recall": round(recall, 4),
            }
    return {"chosen": best, "criterion": "max refusal F1 on dev (ties: lowest threshold)", "curve": curve}


def run_answers(
    pipeline: Pipeline, cases: list[dict], hits: dict[str, list[Hit]], llm: str, threshold: float
) -> tuple[dict, list[dict]]:
    s = pipeline.settings
    rows = []
    for case in cases:
        start = time.perf_counter()
        ans = answer(
            plan_for(case).rerank_query,
            hits[case["id"]],
            llm=llm,
            ollama_host=s.ollama_host,
            ollama_model=s.ollama_model,
            llm_timeout_s=s.llm_timeout_s,
            refuse_below=threshold,
            min_support=s.min_support,
        )
        by_id = {h.section.id: h.section for h in hits[case["id"]]}
        citations = [c for step in ans.steps for c in step.citations]
        rows.append(
            {
                "id": case["id"],
                "stratum": stratum(case),
                "answerable": case["answerable"],
                "covered": ans.covered,
                "refusal_reason": ans.refusal_reason,
                "generator": ans.generator,
                "fallback": bool(ans.fallback_reason),
                "steps": len(ans.steps),
                "dropped_steps": ans.dropped_steps,
                "altered_commands": ans.altered_commands,
                "invalid_citations": ans.invalid_citations,
                "citations": len(citations),
                "gold_citations": sum(is_relevant(case, by_id[c]) for c in citations)
                if case["answerable"]
                else 0,
                "citations_in_retrieved": sum(c in by_id for c in citations),
                "support": [step.support for step in ans.steps],
                "top_score": round(hits[case["id"]][0].score, 3) if hits[case["id"]] else None,
                "seconds": round(time.perf_counter() - start, 2),
            }
        )
    return summarise_answers(rows), rows


def summarise_answers(rows: list[dict]) -> dict:
    tp = sum(1 for r in rows if not r["covered"] and not r["answerable"])
    fp = sum(1 for r in rows if not r["covered"] and r["answerable"])
    fn = sum(1 for r in rows if r["covered"] and not r["answerable"])
    answered = [r for r in rows if r["covered"] and r["answerable"]]
    all_answered = [r for r in rows if r["covered"]]
    written = sum(r["steps"] + r["dropped_steps"] for r in rows)
    cites = sum(r["citations"] for r in answered)
    supports = [x for r in all_answered for x in r["support"]]
    answerable = [r for r in rows if r["answerable"]]
    reasons: dict[str, int] = defaultdict(int)
    for r in rows:
        if not r["covered"]:
            reasons[r["refusal_reason"]] += 1
    return {
        "n": len(rows),
        "n_answerable": len(answerable),
        "n_unanswerable": len(rows) - len(answerable),
        "refusal_precision": round(tp / (tp + fp), 4) if tp + fp else None,
        "refusal_recall": round(tp / (tp + fn), 4) if tp + fn else None,
        "refusals": {"correct": tp, "wrong": fp, "missed": fn, "by_reason": dict(sorted(reasons.items()))},
        "answered_answerable": len(answered),
        "answered_with_gold_citation": round(
            mean([1.0 if r["gold_citations"] else 0.0 for r in answerable]), 4
        ),
        "citation_precision": round(sum(r["gold_citations"] for r in answered) / cites, 4) if cites else None,
        "citations_in_retrieved_set": round(
            sum(r["citations_in_retrieved"] for r in all_answered)
            / max(sum(r["citations"] for r in all_answered), 1),
            4,
        ),
        "groundedness_mean_support": round(mean(supports), 4) if supports else None,
        "steps_written": written,
        "steps_dropped_by_check": sum(r["dropped_steps"] for r in rows),
        "steps_dropped_for_altered_command": sum(r["altered_commands"] for r in rows),
        "invalid_citations_removed": sum(r["invalid_citations"] for r in rows),
        "llm_fallbacks": sum(r["fallback"] for r in rows),
        "p50_seconds": round(statistics.median([r["seconds"] for r in rows]), 2) if rows else None,
    }


# ---- report -----------------------------------------------------------------


def retrieval_table(summary: dict) -> str:
    lines = [
        "| mode | recall@1 | recall@3 | recall@5 | recall@10 | MRR@10 (95% CI) | nDCG@10 "
        "| MRR@10 minus bm25_raw (95% CI) | p50 ms |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for mode, m in summary.items():
        ci = m["mrr@10_ci95"]
        d, dci = m.get("mrr@10_minus_bm25_raw", 0.0), m.get("mrr@10_minus_bm25_raw_ci95", [0.0, 0.0])
        lines.append(
            f"| {mode} | {m['recall@1']:.3f} | {m['recall@3']:.3f} | {m['recall@5']:.3f} "
            f"| {m['recall@10']:.3f} | "
            f"{m['mrr@10']:.3f} ({ci[0]:.3f} to {ci[1]:.3f}) | {m['ndcg@10']:.3f} | "
            f"{d:+.3f} ({dci[0]:+.3f} to {dci[1]:+.3f}) | {m['p50_ms']:.1f} |"
        )
    return "\n".join(lines)


def stratum_table(summary: dict) -> str:
    strata = sorted({s for m in summary.values() for s in m["by_stratum"]})
    lines = ["| mode | " + " | ".join(strata) + " |", "|---|" + "---|" * len(strata)]
    for mode, m in summary.items():
        by = m["by_stratum"]
        cells = [f"{by[s]['recall@5']:.3f} / {by[s]['mrr@10']:.3f} (n={by[s]['n']})" for s in strata]
        lines.append(f"| {mode} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def answers_table(blocks: dict[str, dict]) -> str:
    keys = [
        ("n", "cases"),
        ("n_unanswerable", "unanswerable cases"),
        ("refusal_precision", "refusal precision"),
        ("refusal_recall", "refusal recall"),
        ("answered_with_gold_citation", "answerable cases answered with a gold citation"),
        ("citation_precision", "citation precision (cited sections that are gold)"),
        ("citations_in_retrieved_set", "citations inside the retrieved set"),
        ("groundedness_mean_support", "groundedness proxy (mean word support of kept steps)"),
        ("steps_written", "steps written by the generator"),
        ("steps_dropped_by_check", "steps dropped by the check"),
        (
            "steps_dropped_for_altered_command",
            "of those, dropped because a command was not in the cited section",
        ),
        ("invalid_citations_removed", "citations outside the retrieved set, removed"),
        ("llm_fallbacks", "model calls that failed over to extractive"),
        ("p50_seconds", "p50 seconds per answer"),
    ]
    names = list(blocks)
    lines = ["| metric | " + " | ".join(names) + " |", "|---|" + "---|" * len(names)]
    for key, label in keys:
        lines.append(f"| {label} | " + " | ".join(str(blocks[n].get(key)) for n in names) + " |")
    return "\n".join(lines)


def write_report() -> str:
    out = [
        "# Results",
        "",
        "Written by `runbook-assistant eval --report` from the JSON files in this directory.",
        "",
    ]
    tuning = json.loads((RESULTS / "tuning.json").read_text()) if (RESULTS / "tuning.json").exists() else None
    for split, title in (("heldout", "Held-out split"), ("dev", "Development split")):
        file = RESULTS / f"{split}.json"
        if not file.exists():
            continue
        data = json.loads(file.read_text())
        out += [
            f"## {title}",
            "",
            f"{data['n_cases']} cases ({data['n_answerable']} answerable, "
            f"{data['n_cases'] - data['n_answerable']} unanswerable), "
            f"{data['n_sections']} sections in the index. "
            f"Run on {data['date']}; held-out runs so far: {data.get('runs', 'n/a')}.",
            "",
        ]
        out += ["### Retrieval (answerable cases)", "", retrieval_table(data["retrieval"]), ""]
        out += ["Recall@5 / MRR@10 by kind of case:", "", stratum_table(data["retrieval"]), ""]
        blocks = {f"extractive ({ANSWER_MODE})": data["answers"]["extractive"]}
        llm_file = RESULTS / f"{split}_llm.json"
        if llm_file.exists():
            llm = json.loads(llm_file.read_text())
            blocks[f"{llm['model']} ({ANSWER_MODE})"] = llm["answers"]
        out += [
            f"### Answers and refusals (refusal threshold {data['threshold']})",
            "",
            answers_table(blocks),
            "",
        ]
    if tuning:
        c = tuning["chosen"]
        out += [
            "## Tuning (development split only)",
            "",
            f"Refusal threshold on the top cross-encoder score: {c['threshold']} "
            f"(dev refusal precision {c['precision']}, recall {c['recall']}, F1 {c['f1']}).",
            "",
        ]
    text = "\n".join(out)
    (RESULTS / "results.md").write_text(text)
    return text


# ---- entry point ------------------------------------------------------------


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="runbook-assistant eval")
    ap.add_argument("--split", choices=["dev", "heldout"], default="dev")
    ap.add_argument("--modes", nargs="+", default=None)
    ap.add_argument("--llm", choices=["none", "ollama"], default="none")
    ap.add_argument(
        "--answers-only", action="store_true", help="skip the retrieval tables (use with --llm ollama)"
    )
    ap.add_argument("--rerun-heldout", action="store_true")
    ap.add_argument("--report", action="store_true")
    ap.add_argument(
        "--gate", type=float, default=None, metavar="MIN", help="exit 1 if BM25 recall@5 on dev < MIN"
    )
    ap.add_argument(
        "--limit", type=int, default=None, help="only the first N cases (smoke runs; not for reporting)"
    )
    args = ap.parse_args(argv)
    RESULTS.mkdir(exist_ok=True)

    if args.report:
        print(write_report())
        return

    settings = Settings()
    if args.gate is not None:
        pipeline = Pipeline.from_settings(replace(settings, embed_backend="none", rerank_backend="none"))
        summary, _ = run_retrieval(pipeline, load_cases("dev"), ["bm25"])
        got = summary["bm25"]["recall@5"]
        print(f"bm25 recall@5 on dev = {got:.4f} (n={summary['bm25']['n']}), required >= {args.gate:.4f}")
        raise SystemExit(0 if got >= args.gate else 1)

    cases = load_cases(args.split)[: args.limit]
    out_file = RESULTS / (f"{args.split}_llm.json" if args.llm == "ollama" else f"{args.split}.json")
    runs = 1
    if args.split == "heldout" and out_file.exists() and not args.limit:
        if not args.rerun_heldout:
            raise SystemExit(
                f"{out_file} exists: the held-out split is scored once. Use --rerun-heldout to override."
            )
        runs = json.loads(out_file.read_text()).get("runs", 1) + 1

    pipeline = Pipeline.from_settings(settings)
    modes = args.modes or [m for m in MODES if m in pipeline.retriever.available_modes()]
    data: dict = {
        "split": args.split,
        "date": time.strftime("%Y-%m-%d"),
        "runs": runs,
        "n_cases": len(cases),
        "n_answerable": sum(c["answerable"] for c in cases),
        "n_sections": pipeline.retriever.store.count(),
        "embedder": getattr(pipeline.retriever.embedder, "name", None),
        "reranker": getattr(pipeline.retriever.reranker, "name", None),
    }
    per_case: dict = {}
    if not args.answers_only:
        data["retrieval"], per_case["retrieval"] = run_retrieval(pipeline, cases, modes)

    hits = retrieve_for_answers(pipeline, cases, ANSWER_MODE)
    tuning_file = RESULTS / "tuning.json"
    if args.split == "dev" and not args.limit:
        tuning_file.write_text(json.dumps(tune_threshold(cases, hits), indent=1) + "\n")
    threshold = json.loads(tuning_file.read_text())["chosen"]["threshold"]
    data["threshold"] = threshold

    if args.llm == "ollama":
        data["model"] = settings.ollama_model
        data["answers"], per_case["answers"] = run_answers(pipeline, cases, hits, "ollama", threshold)
    else:
        summary, per_case["answers"] = run_answers(pipeline, cases, hits, "none", threshold)
        data["answers"] = {"extractive": summary}

    if args.limit:
        print(json.dumps(data, indent=1))
        return
    out_file.write_text(json.dumps(data, indent=1) + "\n")
    out_file.with_name(out_file.stem + "_cases.json").write_text(json.dumps(per_case, indent=1) + "\n")
    print(json.dumps({k: v for k, v in data.items() if k != "retrieval"}, indent=1))
    if "retrieval" in data:
        print(retrieval_table(data["retrieval"]))
