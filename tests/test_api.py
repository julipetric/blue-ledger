"""The HTTP API serves the engine's numbers through every registered route."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.main import ROUTES, app
from scripts import portfolio


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.mark.parametrize("name", sorted(ROUTES))
def test_every_route_returns_200_json(client, name):
    response = client.get(f"/api/{name}")
    assert response.status_code == 200
    assert response.json() is not None


def test_route_table_covers_the_documented_endpoints():
    assert {"snapshot", "holdings", "holdings/treemap", "holdings/history", "allocation", "drift",
            "ladder", "milestones", "buffer", "targets", "display", "history", "benchmark"} == set(ROUTES)


def test_allocation_matches_the_engine(client, allocation):
    body = client.get("/api/allocation").json()
    assert body.keys() == allocation.keys()
    for name, bucket in allocation.items():
        if name == "_meta":
            assert body[name] == bucket
        else:
            assert body[name]["usd"] == pytest.approx(bucket["usd"])
            assert body[name]["pct"] == pytest.approx(bucket["pct"])
            assert body[name]["label"] == bucket["label"]


def test_drift_matches_the_engine(client, allocation, plan):
    expected = portfolio.compute_drift(allocation, plan)
    body = client.get("/api/drift").json()
    assert [(r["rule"], r["state"]) for r in body] == [(r["rule"], r["state"]) for r in expected]
    for got, want in zip(body, expected):
        assert got.get("actual_pct", got.get("actual_usd")) == pytest.approx(want.get("actual_pct", want.get("actual_usd")))


def test_milestones_match_the_engine(client, ladder, plan):
    assert client.get("/api/milestones").json() == portfolio.compute_milestones(ladder, plan)


def test_ladder_buffer_and_targets_match_the_engine(client, allocation, ladder, plan):
    assert client.get("/api/ladder").json() == ladder
    assert client.get("/api/buffer").json() == portfolio.compute_buffer_status(allocation, plan)
    milestones = portfolio.compute_milestones(ladder, plan)
    assert client.get("/api/targets").json() == portfolio.compute_targets_progress(allocation, plan, milestones)


def test_snapshot_bundles_the_engine_views(client, entries, options, allocation, plan):
    body = client.get("/api/snapshot").json()
    assert body["summary"] == portfolio.compute_summary(entries, options)
    assert body["lens_totals"] == portfolio.compute_lens_totals(entries, options)
    assert body["allocation"]["_meta"] == allocation["_meta"]
    assert len(body["drift"]) == len(plan["rules"])
    assert set(body["holdings"]) == {"by_broker", "by_type"}


def test_history_and_benchmark_come_from_the_snapshot_log(client):
    assert client.get("/api/history").json() == portfolio.read_snapshot_log()
    assert client.get("/api/benchmark").json() == portfolio.compute_benchmark()


def test_runtime_errors_become_http_500(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_FILE", str(tmp_path / "missing.yaml"))
    response = TestClient(app).get("/api/allocation")
    assert response.status_code == 500
    assert "config file missing" in response.json()["detail"]


def test_unknown_route_is_404(client):
    assert client.get("/api/nope").status_code == 404
