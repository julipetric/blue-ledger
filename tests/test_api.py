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
            "goals", "targets", "display", "history", "benchmark"} <= set(ROUTES)


def test_allocation_matches_the_engine(client, allocation):
    assert client.get("/api/allocation").json() == allocation


def test_drift_goals_and_targets_match_the_engine(client, entries, options, allocation, plan, cfg):
    goals = portfolio.compute_goals(entries, options, plan, cfg)
    assert client.get("/api/drift").json() == portfolio.compute_drift(allocation, plan, cfg)
    assert client.get("/api/goals").json() == goals
    assert client.get("/api/targets").json() == portfolio.compute_targets_progress(allocation, plan, goals)


def test_snapshot_bundles_the_engine_views(client, entries, options, allocation, plan, cfg):
    body = client.get("/api/snapshot").json()
    assert body["summary"] == portfolio.compute_summary(entries, options, "USD")
    assert body["lens_totals"] == portfolio.compute_lens_totals(entries, options, ("USD", "EUR", "USD_REAL"))
    assert body["allocation"]["_meta"] == allocation["_meta"]
    assert len(body["drift"]) == len(plan["rules"])
    assert set(body["holdings"]) == {"by_broker", "by_type"}
    assert body["goals"] == portfolio.compute_goals(entries, options, plan, cfg)


def test_history_and_benchmark_come_from_the_snapshot_log(client, entries, plan, cfg):
    assert client.get("/api/history").json() == portfolio.read_snapshot_log()
    assert client.get("/api/benchmark").json() == portfolio.compute_benchmark(entries, plan, cfg)


def test_runtime_errors_become_http_500(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_FILE", str(tmp_path / "missing.yaml"))
    response = TestClient(app).get("/api/allocation")
    assert response.status_code == 500
    assert "config file missing" in response.json()["detail"]


def test_unknown_route_is_404(client):
    assert client.get("/api/nope").status_code == 404
