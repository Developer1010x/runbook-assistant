import pytest

from runbook_assistant.query import plan_question
from runbook_assistant.retrieve import Retriever, rrf


def test_rrf_math_and_tie_break():
    fused = rrf([[1, 2, 3], [2, 1, 4]], k=60)
    assert [rid for rid, _ in fused] == [1, 2, 3, 4]
    assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62)
    assert fused[2][1] == pytest.approx(1 / 63)


@pytest.mark.parametrize("mode", ["bm25_raw", "bm25", "dense", "hybrid", "hybrid_rerank"])
def test_every_mode_finds_the_right_document(pipeline, mode):
    hits = pipeline.retriever.search(plan_question("pod keeps restarting in CrashLoopBackOff"), mode, 3)
    assert hits[0].section.doc_id == "demo:PodCrashLooping.md"
    assert len({h.section.id for h in hits}) == len(hits)


def test_modes_depend_on_loaded_models(pipeline):
    store = pipeline.retriever.store
    assert Retriever(store).available_modes() == ("bm25_raw", "bm25")
    assert Retriever(store, pipeline.retriever.embedder).available_modes()[-1] == "hybrid"
    with pytest.raises(ValueError):
        Retriever(store).search(plan_question("x y z"), "dense", 3)


def test_search_is_deterministic(pipeline):
    plan = plan_question("replica disk saturated")
    a = [h.section.id for h in pipeline.retriever.search(plan, "hybrid", 5)]
    assert a == [h.section.id for h in pipeline.retriever.search(plan, "hybrid", 5)]
