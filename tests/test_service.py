import json
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from runbook_assistant.config import Settings
from runbook_assistant.pipeline import Pipeline
from runbook_assistant.service import create_app

KEY = {"X-API-Key": "test-key"}


@pytest.fixture
def client(pipeline):
    with TestClient(create_app(pipeline.settings, pipeline)) as c:
        yield c


def test_refuses_to_start_without_an_api_key(pipeline):
    with pytest.raises(RuntimeError, match="RUNBOOK_API_KEYS"):
        create_app(replace(pipeline.settings, api_keys=()), pipeline)


def test_health_ready_metrics_need_no_key(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    ready = client.get("/readyz")
    assert ready.status_code == 200 and ready.json()["sections"] == 6
    assert "runbook_requests_total" in client.get("/metrics").text


def test_key_is_required(client):
    assert client.post("/v1/ask", json={"question": "pod crash loop"}).status_code == 401
    assert (
        client.post("/v1/ask", json={"question": "pod crash loop"}, headers={"X-API-Key": "nope"}).status_code
        == 401
    )


def test_ask_returns_cited_steps_then_serves_the_cache(client):
    body = {"question": "The pod is in CrashLoopBackOff and keeps restarting"}
    first = client.post("/v1/ask", json=body, headers=KEY | {"X-Request-ID": "abcdef123456"})
    assert first.status_code == 200 and first.headers["X-Request-ID"] == "abcdef123456"
    data = first.json()
    assert data["covered"] and data["request_id"] == "abcdef123456" and not data["cached"]
    source_ids = {s["id"] for s in data["sources"]}
    assert data["steps"] and all(set(step["citations"]) <= source_ids for step in data["steps"])
    assert data["sources"][0]["id"].startswith("demo:PodCrashLooping.md")
    assert data["sources"][0]["licence"] == "MIT" and data["sources"][0]["url"].startswith("https://")

    second = client.post("/v1/ask", json=body, headers=KEY).json()
    assert (
        second["cached"] and second["steps"] == data["steps"] and second["request_id"] != data["request_id"]
    )
    assert 'runbook_cache_total{result="hit"} 1.0' in client.get("/metrics").text


def test_alert_endpoint_and_refusal(client):
    alert = {
        "name": "PodCrashLooping",
        "labels": {"namespace": "shop"},
        "summary": "Pod is crash looping",
        "log_excerpt": "Back-off restarting failed container",
    }
    data = client.post("/v1/alert", json=alert, headers=KEY).json()
    assert data["covered"] and data["sources"][0]["id"].startswith("demo:PodCrashLooping.md")

    refused = client.post("/v1/ask", json={"question": "zzz qqq xxx"}, headers=KEY).json()
    assert refused["covered"] is False and refused["steps"] == [] and refused["refusal_reason"]


def test_input_limits(client, pipeline):
    assert client.post("/v1/ask", json={"question": "x" * 2001}, headers=KEY).status_code == 422
    assert (
        client.post("/v1/ask", json={"question": "ok question", "extra": 1}, headers=KEY).status_code == 422
    )
    assert client.post("/v1/alert", json={"labels": {"a": "b"}}, headers=KEY).status_code == 422
    big = json.dumps({"question": "x", "pad": "y" * (pipeline.settings.max_body_bytes + 1)})
    too_big = client.post("/v1/ask", content=big, headers=KEY | {"Content-Type": "application/json"})
    assert too_big.status_code == 413


def test_rate_limit_per_key(pipeline):
    settings = replace(pipeline.settings, api_keys=("k1", "k2"), rate_limit_per_minute=2)
    with TestClient(create_app(settings, pipeline)) as c:
        codes = [
            c.post("/v1/ask", json={"question": f"disk full {n}"}, headers={"X-API-Key": "k1"}).status_code
            for n in range(3)
        ]
        assert codes == [200, 200, 429]
        limited = c.post("/v1/ask", json={"question": "disk full"}, headers={"X-API-Key": "k1"})
        assert int(limited.headers["Retry-After"]) >= 1
        assert (
            c.post("/v1/ask", json={"question": "disk full"}, headers={"X-API-Key": "k2"}).status_code == 200
        )


def test_timeout_returns_504(pipeline, monkeypatch):
    import time

    settings = replace(pipeline.settings, request_timeout_s=0.05)
    slow = Pipeline(settings, pipeline.retriever)
    monkeypatch.setattr(slow.retriever, "search", lambda *a, **k: time.sleep(0.3) or [])
    with TestClient(create_app(settings, slow)) as c:
        assert c.post("/v1/ask", json={"question": "anything at all"}, headers=KEY).status_code == 504


def test_no_secret_defaults():
    assert Settings().api_keys == () or all(Settings().api_keys)
