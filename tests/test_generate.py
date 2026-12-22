from runbook_assistant import generate
from runbook_assistant.generate import (
    answer,
    check_steps,
    commands_copied,
    extractive_candidates,
    parse_steps,
    support,
)
from runbook_assistant.query import plan_question


def hits_for(pipeline, question, k=3):
    return pipeline.retriever.search(plan_question(question), "hybrid_rerank", k)


def crash_hits(pipeline):
    """Hits for a crash-loop question, and the 1-based position of the Mitigation section among them."""
    hits = hits_for(pipeline, "pod CrashLoopBackOff restarting, check events and logs", k=5)
    return hits, 1 + [h.section.id for h in hits].index("demo:PodCrashLooping.md#mitigation")


def test_parse_steps_reads_numbers_and_citations():
    raw = (
        "Here you go:\n1. Check the pod events [1].\n2) Read logs [2, 3]\n- Roll back [S1]\nno list here [2]"
    )
    assert parse_steps(raw) == [
        ("Check the pod events.", [1]),
        ("Read logs.", [2, 3]),
        ("Roll back.", [1]),
    ]


def test_check_drops_uncited_out_of_range_and_unsupported_steps(pipeline):
    hits, n = crash_hits(pipeline)
    candidates = [
        ("Check the pod events with kubectl describe pod.", [n]),
        ("Restart the whole datacentre immediately.", [n]),  # cited but not in the section
        ("Check the pod events.", []),  # no citation
        ("Check the pod events.", [9]),  # citation outside the retrieved set
    ]
    steps, dropped, invalid, altered = check_steps(candidates, hits, min_support=0.5)
    assert [s.text for s in steps] == ["Check the pod events with kubectl describe pod."]
    assert steps[0].citations == ("demo:PodCrashLooping.md#mitigation",)
    assert (dropped, invalid, altered) == (3, 1, 0)


def test_a_command_must_be_copied_from_the_cited_section(pipeline):
    hits, n = crash_hits(pipeline)
    candidates = [
        ("Read the logs with `kubectl logs --previous`.", [n]),
        ("Read the logs with `kubectl logs   --previous`.", [n]),  # whitespace differences are fine
        (
            "Read the logs of the previous container with `kubectl logs --previous --all-pods`.",
            [n],
        ),  # invented flag
        ("Check the pod events with `pod-doctor --fix`.", [n]),  # invented tool, familiar words
    ]
    steps, dropped, _, altered = check_steps(candidates, hits, min_support=0.5)
    assert len(steps) == 2 and (dropped, altered) == (2, 2)
    assert commands_copied("no code here", ["anything"])


def test_parse_steps_joins_continuation_lines_and_code_blocks():
    raw = (
        "1. Check the disk:\n\n   ```shell\n   df -h\n   ```\n\n   [2]\n"
        "2. Then expand the volume\n   if growth is expected [1].\nHope this helps!"
    )
    assert parse_steps(raw) == [
        ("Check the disk: `df -h`.", [2]),
        ("Then expand the volume if growth is expected.", [1]),
    ]


def test_support_is_a_word_share():
    assert support("check the pod events", ["Check pod events with kubectl"]) == 1.0
    assert support("reboot the router", ["Check pod events"]) == 0.0
    assert support("the and of", ["anything"]) == 0.0


def test_extractive_answer_is_deterministic_and_cites_retrieved_sections(pipeline):
    hits = hits_for(pipeline, "disk volume out of space")
    first = answer("disk volume out of space", hits, llm="none")
    assert first == answer("disk volume out of space", hits, llm="none")
    assert first.covered and first.generator == "extractive"
    ids = {h.section.id for h in hits}
    assert all(c in ids for step in first.steps for c in step.citations)
    assert any("df -h" in step.text for step in first.steps)
    assert extractive_candidates(hits)[0][1] == [
        1 + [h.section.id for h in hits].index(first.steps[0].citations[0])
    ]


def test_refuses_below_threshold_and_on_empty_results(pipeline):
    hits = hits_for(pipeline, "how do I rebalance kafka partitions")
    low = answer("q", hits, llm="none", refuse_below=hits[0].score + 1)
    assert not low.covered and low.refusal_reason == "low_retrieval_score" and low.steps == ()
    assert answer("q", [], llm="none").refusal_reason == "no_results"


def test_model_reply_is_checked(pipeline, monkeypatch):
    hits, n = crash_hits(pipeline)
    reply = (
        f"1. Check the pod events with kubectl describe pod [{n}].\n"
        f"2. Buy more servers from the vendor [{n}].\n3. Do it [7]."
    )
    monkeypatch.setattr(generate, "ollama_chat", lambda *a, **k: reply)
    got = answer("q", hits, llm="ollama")
    assert got.generator == "ollama" and got.covered and len(got.steps) == 1
    assert got.dropped_steps == 2 and got.invalid_citations == 1


def test_model_decline_and_ungrounded_reply_are_refusals(pipeline, monkeypatch):
    hits = hits_for(pipeline, "pod CrashLoopBackOff restarting")
    monkeypatch.setattr(generate, "ollama_chat", lambda *a, **k: "NOT_COVERED")
    assert answer("q", hits, llm="ollama").refusal_reason == "model_declined"
    monkeypatch.setattr(
        generate, "ollama_chat", lambda *a, **k: "1. Reinstall the operating system.\n2. Call the vendor [1]."
    )
    got = answer("q", hits, llm="ollama")
    assert not got.covered and got.refusal_reason == "ungrounded" and got.steps == ()


def test_model_failure_falls_back_to_extractive(pipeline, monkeypatch):
    def boom(*a, **k):
        raise generate.OllamaError("ConnectError: refused")

    monkeypatch.setattr(generate, "ollama_chat", boom)
    got = answer("q", hits_for(pipeline, "pod CrashLoopBackOff restarting"), llm="ollama")
    assert got.covered and got.generator == "extractive" and "refused" in got.fallback_reason
