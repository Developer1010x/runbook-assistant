import json
import math
from pathlib import Path

import pytest

from runbook_assistant import evaluate as ev
from runbook_assistant.config import ROOT, Settings
from runbook_assistant.corpus import iter_corpus


def test_ranking_metrics():
    rels = [False, True, False, True]
    assert ev.hit_at(rels, 1) == 0.0 and ev.hit_at(rels, 2) == 1.0
    assert ev.reciprocal_rank(rels) == 0.5 and ev.reciprocal_rank([False] * 12) == 0.0
    expected = (1 / math.log2(3) + 1 / math.log2(5)) / (1 + 1 / math.log2(3))
    assert ev.ndcg(rels, n_relevant=2) == pytest.approx(expected)
    assert ev.ndcg([True], n_relevant=1) == 1.0 and ev.ndcg([False], n_relevant=0) == 0.0


def test_bootstrap_interval_contains_the_mean_and_is_seeded():
    values = [0.0, 1.0] * 50
    low, high = ev.bootstrap_ci(values)
    assert low < 0.5 < high and (low, high) == ev.bootstrap_ci(values)


def test_refusal_summary_counts():
    def row(answerable, covered, gold=0, cites=0):
        return {
            "answerable": answerable,
            "covered": covered,
            "refusal_reason": "" if covered else "low",
            "generator": "extractive",
            "fallback": False,
            "steps": cites,
            "dropped_steps": 0,
            "altered_commands": 0,
            "invalid_citations": 0,
            "citations": cites,
            "gold_citations": gold,
            "citations_in_retrieved": cites,
            "support": [1.0] * cites,
            "seconds": 0.1,
        }

    rows = [
        row(True, True, 2, 2),
        row(True, True, 0, 2),
        row(True, False),
        row(False, False),
        row(False, True, 0, 1),
    ]
    s = ev.summarise_answers(rows)
    assert s["refusal_precision"] == 0.5 and s["refusal_recall"] == 0.5
    assert s["citation_precision"] == 0.5
    assert s["answered_with_gold_citation"] == pytest.approx(1 / 3, abs=1e-4)
    assert s["citations_in_retrieved_set"] == 1.0


def test_relevance_uses_sections_when_given(pipeline):
    sections = {s.id: s for s in pipeline.retriever.store.all_sections()}
    fix = sections["demo:DiskFull.md#fix"]
    assert ev.is_relevant({"gold_sections": [], "gold_docs": ["demo:DiskFull.md"]}, fix)
    assert not ev.is_relevant(
        {"gold_sections": ["demo:DiskFull.md#diagnosis"], "gold_docs": ["demo:DiskFull.md"]}, fix
    )


def test_end_to_end_on_the_demo_corpus(pipeline):
    cases = [
        {
            "id": "c1",
            "kind": "question",
            "origin": "t",
            "question": "pod CrashLoopBackOff restarting",
            "gold_docs": ["demo:PodCrashLooping.md"],
            "gold_sections": [],
            "answerable": True,
        },
        {
            "id": "c2",
            "kind": "alert",
            "origin": "t",
            "form": "named",
            "answerable": True,
            "gold_sections": [],
            "alert": {
                "name": "DiskFillingUp",
                "summary": "disk volume space",
                "labels": {},
                "description": "",
                "log_excerpt": "",
            },
            "gold_docs": ["demo:DiskFull.md"],
        },
        {
            "id": "c3",
            "kind": "question",
            "origin": "t",
            "question": "zzz qqq",
            "gold_docs": [],
            "gold_sections": [],
            "answerable": False,
        },
    ]
    summary, rows = ev.run_retrieval(pipeline, cases, ["bm25_raw", "hybrid"])
    assert summary["hybrid"]["n"] == 2 and summary["hybrid"]["recall@5"] == 1.0
    assert "mrr@10_minus_bm25_raw" in summary["hybrid"]
    hits = ev.retrieve_for_answers(pipeline, cases, "hybrid_rerank")
    tuned = ev.tune_threshold(cases, hits)
    answers, _ = ev.run_answers(pipeline, cases, hits, "none", tuned["chosen"]["threshold"])
    assert answers["refusal_recall"] == 1.0 and answers["citations_in_retrieved_set"] == 1.0


# ---- the shipped case set and corpus ------------------------------------------------


@pytest.fixture(scope="module")
def cases():
    return ev.load_cases(None)


def test_case_set_meets_the_stated_size(cases):
    assert len(cases) >= 200
    assert sum(not c["answerable"] for c in cases) >= 30
    assert len({c["id"] for c in cases}) == len(cases)
    assert {c["split"] for c in cases} == {"dev", "heldout"}


def test_no_gold_document_is_in_both_splits(cases):
    dev = {d for c in cases if c["split"] == "dev" for d in c["gold_docs"]}
    held = {d for c in cases if c["split"] == "heldout" for d in c["gold_docs"]}
    assert not dev & held


def test_gold_labels_point_at_sections_that_exist(cases):
    sections = list(iter_corpus(ROOT / "data" / "corpus", ROOT / "data" / "sources.json"))
    docs, ids = {s.doc_id for s in sections}, {s.id for s in sections}
    assert len(sections) >= 300 and len(ids) == len(sections)
    for case in cases:
        assert set(case["gold_docs"]) <= docs and set(case["gold_sections"]) <= ids
        assert bool(case["gold_docs"]) == case["answerable"]


def test_default_refusal_threshold_is_the_tuned_one():
    tuning = Path(ROOT / "results" / "tuning.json")
    if not tuning.exists():
        pytest.skip("results/tuning.json not generated yet")
    assert Settings().refuse_below == json.loads(tuning.read_text())["chosen"]["threshold"]
