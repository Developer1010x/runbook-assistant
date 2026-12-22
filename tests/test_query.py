from runbook_assistant.query import Alert, clean_log_line, log_signature, plan_alert, plan_question
from runbook_assistant.text import split_camel


def test_split_camel():
    assert split_camel("KubePodCrashLooping") == "Kube Pod Crash Looping"
    assert split_camel("etcdNoLeader") == "etcd No Leader"
    assert split_camel("KubeAPIErrorBudgetBurn") == "Kube API Error Budget Burn"
    assert split_camel("kube_persistent_volume_claim") == "kube persistent volume claim"


def test_log_cleaning_removes_instance_noise():
    line = (
        "2026-11-03T09:14:22.118Z Warning BackOff pod/checkout-7d9f8c6b54-x2x9q restarting failed container "
        "from 10.42.3.17:8080 id 1c2f6f0e-8a53-4c7e-9d0a-0f4be1f6a001"
    )
    cleaned = clean_log_line(line)
    assert "2026" not in cleaned and "10.42" not in cleaned and "1c2f6f0e" not in cleaned
    assert "x2x9q" not in cleaned and "checkout" in cleaned
    assert "restarting failed container" in cleaned


def test_log_signature_puts_error_lines_first_and_dedupes():
    excerpt = "starting worker pool\nconnection refused by upstream\nstarting worker pool\nall good here now"
    assert log_signature(excerpt, max_lines=2) == ["connection refused by upstream", "starting worker pool"]


def test_plan_alert_keeps_the_problem_and_drops_the_instance():
    alert = Alert(
        name="KubePodCrashLooping",
        labels={
            "namespace": "payments",
            "pod": "checkout-abc",
            "severity": "warning",
            "job": "kube-state-metrics",
        },
        summary="Pod is crash looping.",
        description="Pod payments/checkout-abc is in waiting state (reason: CrashLoopBackOff).",
        log_excerpt="2026-11-03T09:14:20Z panic: runtime error: nil pointer dereference",
    )
    plan = plan_alert(alert)
    assert (
        plan.queries[0]
        == "KubePodCrashLooping Kube Pod Crash Looping Pod is crash looping. kube-state-metrics"
    )
    assert "payments" not in plan.queries[1] and "checkout-abc" not in plan.queries[1]
    assert "CrashLoopBackOff" in plan.queries[1]
    assert plan.queries[2] == "panic: runtime error: nil pointer dereference"
    assert plan.rerank_query.startswith("Kube Pod Crash Looping. Pod is crash looping.")
    assert "namespace=payments" in plan.raw  # the baseline sees the unprocessed payload


def test_plan_alert_without_a_name():
    plan = plan_alert(Alert(name="", description="etcd cluster has no leader."))
    assert plan.queries == ("etcd cluster has no leader.",)
    assert plan.rerank_query == "etcd cluster has no leader."


def test_plan_question_normalises_whitespace():
    assert plan_question("  how   do I\nfix it? ").queries == ("how do I fix it?",)
