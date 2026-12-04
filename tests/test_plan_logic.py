"""Drift rules, savings goals and targets on small synthetic inputs."""

from __future__ import annotations

import pytest
import yaml

from scripts import lenses, portfolio
from tests import argentina

CASH_USD = "Assets:Broker:Alpha:Cash:USD"
CASH_ARS = "Assets:Broker:Alpha:Cash:ARS"


def alloc(**buckets):
    """Allocation dict from bucket=(value, pct) pairs."""
    return {name: {"value": value, "pct": pct, "label": name.title()} for name, (value, pct) in buckets.items()}


# ─── Drift per rule kind ─────────────────────────────────────────────────────

MAX_PCT = {"id": "cap", "kind": "max_pct", "bucket": "eq", "cap_pct": 6}
PCT_RANGE = {"id": "range", "kind": "pct_range", "bucket": "bonds", "target_pct_low": 15, "target_pct_high": 20}
BAND = {"id": "band", "kind": "amount_band", "bucket": "cash", "floor": 1000, "cap": 2500}


@pytest.mark.parametrize("pct, state, drift", [(6.5, "alert", 0.5), (6.0, "ok", 0.0), (3.0, "ok", -3.0)])
def test_max_pct(pct, state, drift):
    result = portfolio.evaluate_rule(MAX_PCT, alloc(eq=(100, pct)))
    assert result["state"] == state
    assert result["drift_pct"] == drift
    assert result["threshold_pct"] == 6
    assert result["actual_pct"] == pct


@pytest.mark.parametrize("pct, drift", [(25, 5), (12, -3), (15, 0), (17.5, 0), (20, 0)])
def test_pct_range_is_soft_outside_the_range_and_never_alerts(pct, drift):
    result = portfolio.evaluate_rule(PCT_RANGE, alloc(bonds=(100, pct)))
    assert result["drift_pct"] == drift
    assert result["state"] == ("ok" if drift == 0 else "soft")


@pytest.mark.parametrize("value, state", [(500, "warn"), (1000, "ok"), (1800, "ok"), (2500, "ok"), (3000, "alert")])
def test_amount_band(value, state):
    result = portfolio.evaluate_rule(BAND, alloc(cash=(value, 5)), "€")
    assert result["state"] == state
    assert (result["actual"], result["floor"], result["cap"]) == (value, 1000, 2500)
    assert f"€{value:,.0f}" in result["label"]


@pytest.mark.parametrize("value", [100, 1800, 9000])
def test_suspended_amount_band_is_always_ok(value):
    result = portfolio.evaluate_rule({**BAND, "suspended": True}, alloc(cash=(value, 5)))
    assert result["state"] == "ok"
    assert result["suspended"] is True
    assert "suspended" in result["label"]


def test_rule_on_missing_bucket_reads_zero():
    assert portfolio.evaluate_rule(MAX_PCT, {})["actual_pct"] == 0.0
    assert portfolio.evaluate_rule(BAND, {})["state"] == "warn"


def test_unknown_rule_kind_raises():
    with pytest.raises(RuntimeError, match="unknown kind"):
        portfolio.evaluate_rule({"id": "x", "kind": "bogus", "bucket": "b"}, {})


# ─── Goals ───────────────────────────────────────────────────────────────────
#
# The Argentine fixture holds 500 USD and 1,000,000 ARS in cash: 500 and 909.09 MEP dollars.


@pytest.fixture(scope="module")
def ledger(tmp_path_factory):
    env = argentina.build(tmp_path_factory.mktemp("goals"))
    with pytest.MonkeyPatch.context() as patch:
        for key, value in env.items():
            patch.setenv(key, value)
        entries, options = portfolio.load_ledger()
        yield entries, options, lenses.load()


@pytest.fixture(autouse=True)
def valuation(monkeypatch):
    monkeypatch.setenv("VALUATION_DATE", argentina.VALUATION)


def goals_of(ledger, goals, savings=100):
    entries, options, cfg = ledger
    return portfolio.compute_goals(entries, options, {"savings_per_month": savings, "goals": goals}, cfg)


def goal(goal_id, amount, *accounts, **extra):
    return {"id": goal_id, "amount": amount, "accounts": list(accounts), **extra}


def test_open_goals_estimate_the_gaps_of_this_and_earlier_goals(ledger):
    result = goals_of(ledger, [goal("a", 800, CASH_USD, name="First"), goal("b", 1000, CASH_ARS)])
    first, second = result["goals"]
    assert result["savings_per_month"] == 100 and result["lens"] == "USDMEP"
    assert (first["name"], first["current"], first["gap"], first["done"]) == ("First", 500.0, 300.0, False)
    assert first["eta_months"] == 3.0
    assert first["pct_filled"] == 62.5
    assert second["name"] == "b"
    assert second["gap"] == pytest.approx(90.91)
    assert second["eta_months"] == 3.9


def test_reached_goal_has_no_estimate_and_adds_no_gap(ledger):
    first, second = goals_of(ledger, [goal("a", 400, CASH_USD), goal("b", 1000, CASH_ARS)])["goals"]
    assert (first["done"], first["gap"], first["eta_months"], first["pct_filled"]) == (True, 0.0, None, 100.0)
    assert second["eta_months"] == 0.9


@pytest.mark.parametrize("savings", [0, None])
def test_without_savings_open_goals_have_no_estimate(ledger, savings):
    (only,) = goals_of(ledger, [goal("a", 800, CASH_USD)], savings)["goals"]
    assert only["eta_months"] is None and only["done"] is False


def test_account_without_balance_counts_zero(ledger):
    (only,) = goals_of(ledger, [goal("a", 100, "Assets:Nowhere")])["goals"]
    assert only["current"] == 0 and only["gap"] == 100


def test_a_plan_without_goals_has_an_empty_list(ledger):
    assert goals_of(ledger, [])["goals"] == []


def test_an_account_in_two_goals_is_rejected_on_load(tmp_path, monkeypatch):
    env = argentina.build(tmp_path)
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    plan = {"goals": [goal("a", 1, CASH_USD), goal("b", 1, CASH_USD)]}
    (tmp_path / "plan.yaml").write_text(yaml.safe_dump(plan), encoding="utf-8")
    with pytest.raises(RuntimeError, match=CASH_USD):
        portfolio.load_data()


# ─── Targets ─────────────────────────────────────────────────────────────────

NO_GOALS = {"goals": []}


def targets_plan(**targets):
    return {"targets": targets}


@pytest.mark.parametrize("pct, arrow", [(30, "down"), (10, "up"), (17, "check")])
def test_reduce_target_arrow(pct, arrow):
    plan = targets_plan(bonds={"phase": "reduce", "start_pct": 30, "target_pct_low": 15, "target_pct_high": 20})
    (entry,) = portfolio.compute_targets_progress(alloc(bonds=(1, pct)), plan, NO_GOALS)
    assert entry["arrow"] == arrow
    assert entry["arrow_color"] == portfolio.ARROW_GOOD
    assert entry["show_progress_bar"] is True


@pytest.mark.parametrize("pct, progress", [(40, 0.0), (30, 50.0), (20, 100.0), (10, 100.0), (45, 0.0)])
def test_reduce_target_progress_bar(pct, progress):
    plan = targets_plan(bonds={"phase": "reduce", "start_pct": 40, "target_pct_low": 15, "target_pct_high": 20})
    (entry,) = portfolio.compute_targets_progress(alloc(bonds=(1, pct)), plan, NO_GOALS)
    assert entry["progress_toward_target"] == progress


@pytest.mark.parametrize("done, word", [(False, "pending"), (True, "reached")])
def test_grow_target_label_follows_its_goal(done, word):
    plan = targets_plan(eq={"phase": "grow", "after_goal": "home"})
    goals = {"goals": [{"id": "home", "name": "Home deposit", "done": done}]}
    (entry,) = portfolio.compute_targets_progress(alloc(eq=(1, 10)), plan, goals)
    assert entry["phase_label"] == f"grow · after Home deposit ({word})"
    assert entry["arrow"] == "up" and entry["show_progress_bar"] is False


def test_monitor_and_operational_targets():
    plan = {
        "rules": [{**BAND, "suspended": True}],
        "targets": {"eq": {"phase": "monitor", "cap_pct": 6}, "cash": {"phase": "operational", "rule": "band"}},
    }
    eq, cash = portfolio.compute_targets_progress(alloc(eq=(50, 7.123), cash=(1234.567, 3)), plan, NO_GOALS)
    assert (eq["arrow"], eq["arrow_color"]) == ("none", portfolio.ARROW_NEUTRAL)
    assert eq["phase_label"] == "monitor · cap 6%"
    assert eq["current_pct"] == 7.1 and eq["current_value"] is None
    assert cash["phase_label"] == "operational · band suspended"
    assert cash["current_value"] == 1234.57


def test_targets_keep_plan_order_and_display_names():
    plan = targets_plan(b={"phase": "grow"}, a={"phase": "grow"})
    result = portfolio.compute_targets_progress(alloc(a=(1, 1)), plan, NO_GOALS)
    assert [r["bucket"] for r in result] == ["b", "a"]
    assert [r["display_name"] for r in result] == ["b", "A"]
