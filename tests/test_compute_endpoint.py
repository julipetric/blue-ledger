"""POST /api/compute: rate limit, result cache and error mapping."""

from __future__ import annotations

import copy

import fakeredis
import pytest
from fastapi.testclient import TestClient

from backend import compute, kv
from backend.main import app
from scripts import settings, views


@pytest.fixture(autouse=True)
def redis_server(monkeypatch):
    for name in ("REDIS_URL", "KV_URL"):
        monkeypatch.delenv(name, raising=False)
    server = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(kv, "_client", server)
    return server


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture
def doc():
    data = views.load()
    return copy.deepcopy(settings.current_document(data.plan, data.buckets, data.cfg))


@pytest.fixture
def engine_calls(monkeypatch):
    """Counts the full computations (the ones that read the ledger) and answers instantly."""
    calls = []

    def fake(data, document):
        calls.append(document)
        return {"marker": len(calls)}

    monkeypatch.setattr(settings, "compute_views", fake)
    return calls


def test_the_twenty_first_request_in_a_minute_is_429(client, doc, engine_calls):
    codes = [client.post("/api/compute", json=doc).status_code for _ in range(21)]
    assert codes[:20] == [200] * 20 and codes[20] == 429


def test_the_limit_is_per_client_address(client, doc, engine_calls):
    for _ in range(20):
        client.post("/api/compute", json=doc, headers={"x-forwarded-for": "198.51.100.1, 10.0.0.1"})
    assert client.post("/api/compute", json=doc,
                       headers={"x-forwarded-for": "198.51.100.1"}).status_code == 429
    assert client.post("/api/compute", json=doc,
                       headers={"x-forwarded-for": "198.51.100.2"}).status_code == 200


def test_an_identical_document_is_served_from_the_cache(client, doc, engine_calls, redis_server):
    first = client.post("/api/compute", json=doc).json()
    second = client.post("/api/compute", json=dict(reversed(list(doc.items())))).json()
    assert first == second == {"views": {"marker": 1}}
    assert len(engine_calls) == 1
    keys = redis_server.keys("bl:views:demo:*")
    assert len(keys) == 1 and 0 < redis_server.ttl(keys[0]) <= 3600
    changed = copy.deepcopy(doc)
    changed["savings_per_month"] = 1
    assert client.post("/api/compute", json=changed).json() == {"views": {"marker": 2}}


def test_an_invalid_document_is_422_before_any_data_is_loaded(client, doc, monkeypatch):
    def forbidden():
        raise AssertionError("the data must not be loaded")

    monkeypatch.setattr(views, "load", forbidden)
    doc["goals"][0]["amount"] = 0
    response = client.post("/api/compute", json=doc)
    assert response.status_code == 422 and response.json()["detail"]


def test_an_unknown_account_is_still_rejected_with_the_data_loaded(client, doc, redis_server):
    doc["goals"][0]["accounts"] = ["Assets:Nowhere"]
    response = client.post("/api/compute", json=doc)
    assert response.status_code == 422 and any("Assets:Nowhere" in m for m in response.json()["detail"])
    assert redis_server.keys("bl:views:demo:*") == []


def test_an_engine_error_is_422_without_paths(client, doc, monkeypatch, redis_server):
    def broken(data, document):
        raise RuntimeError(r"no price at C:\Users\someone\secret\prices.beancount or /srv/app/ledger.beancount")

    monkeypatch.setattr(settings, "compute_views", broken)
    response = client.post("/api/compute", json=doc)
    assert response.status_code == 422
    text = " ".join(response.json()["detail"])
    assert "no price" in text and "Users" not in text and "/srv" not in text
    assert redis_server.keys("bl:views:demo:*") == []


def test_a_data_loading_failure_is_500_without_paths(client, doc, monkeypatch):
    def broken():
        raise RuntimeError("plan file missing: /srv/app/plan.yaml")

    monkeypatch.setattr(views, "load", broken)
    response = client.post("/api/compute", json=doc)
    assert response.status_code == 500 and "/srv" not in response.text


def test_nothing_is_cached_when_the_install_can_rewrite_its_plan(client, doc, engine_calls, redis_server,
                                                                  monkeypatch):
    monkeypatch.setenv("CONFIG_WRITABLE", "1")
    client.post("/api/compute", json=doc)
    client.post("/api/compute", json=doc)
    assert len(engine_calls) == 2 and redis_server.keys("bl:views:demo:*") == []


def test_the_cache_key_names_the_engine(monkeypatch):
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "abc123")
    assert compute.engine_id() == "abc123"
    monkeypatch.delenv("VERCEL_GIT_COMMIT_SHA")
    assert compute.engine_id() == compute.ENGINE_VERSION
