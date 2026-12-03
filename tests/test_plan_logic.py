"""Drift rules, cushion status, ladder, milestones and targets on small synthetic inputs."""

from __future__ import annotations

import pytest

from scripts import portfolio

LADDER_BUCKET = "Assets:Broker:Gamma:MMARS"


def alloc(**buckets):
    """Allocation dict from bucket=(usd, pct) pairs."""
    return {name: {"usd": usd, "pct": pct, "label": name.title()} for name, (usd, pct) in buckets.items()}


# ─── Drift per rule kind ─────────────────────────────────────────────────────

MAX_PCT = {"id": "cap", "kind": "max_pct", "bucket": "eq", "cap_pct": 6}
PCT_RANGE = {"id": "range", "kind": "pct_range", "bucket": "sov", "target_pct_low": 15, "target_pct_high": 20}
USD_BAND = {"id": "band", "kind": "usd_band", "bucket": "peso", "floor_usd": 1000, "cap_usd": 2500}


@pytest.mark.parametrize("pct, state, drift", [(6.5, "alert", 0.5), (6.0, "ok", 0.0), (3.0, "ok", -3.0)])
def test_max_pct(pct, state, drift):
    result = portfolio.evaluate_rule(MAX_PCT, alloc(eq=(100, pct)))
    assert result["state"] == state
    assert result["drift_pct"] == drift
    assert result["threshold_pct"] == 6
    assert result["actual_pct"] == pct


@pytest.mark.parametrize("pct, drift", [(25, 5), (12, -3), (15, 0), (17.5, 0), (20, 0)])
def test_pct_range_is_soft_outside_the_range_and_never_alerts(pct, drift):
    result = portfolio.evaluate_rule(PCT_RANGE, alloc(sov=(100, pct)))
    assert result["drift_pct"] == drift
    assert result["state"] == ("ok" if drift == 0 else "soft")
    assert result["state"] != "alert"


@pytest.mark.parametrize("usd, state", [(500, "warn"), (1000, "ok"), (1800, "ok"), (2500, "ok"), (3000, "alert")])
def test_usd_band(usd, state):
    assert portfolio.evaluate_rule(USD_BAND, alloc(peso=(usd, 5)))["state"] == state


@pytest.mark.parametrize("usd", [100, 1800, 9000])
def test_suspended_usd_band_is_always_ok(usd):
    result = portfolio.evaluate_rule({**USD_BAND, "suspended": True}, alloc(peso=(usd, 5)))
    assert result["state"] == "ok"
    assert result["suspended"] is True
    assert "suspended" in result["label"]


def test_rule_on_missing_bucket_reads_zero():
    assert portfolio.evaluate_rule(MAX_PCT, {})["actual_pct"] == 0.0
    assert portfolio.evaluate_rule(USD_BAND, {})["state"] == "warn"


def test_unknown_rule_kind_raises():
    with pytest.raises(RuntimeError, match="unknown kind"):
        portfolio.evaluate_rule({"id": "x", "kind": "bogus", "bucket": "b"}, {})


def test_compute_drift_keeps_plan_order():
    plan = {"rules": [USD_BAND, MAX_PCT, PCT_RANGE]}
    result = portfolio.compute_drift(alloc(eq=(1, 1), sov=(1, 1), peso=(1500, 1)), plan)
    assert [r["rule"] for r in result] == ["band", "cap", "range"]
    assert portfolio.compute_drift({}, {}) == []


# ─── Cushion status ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("usd, status", [(500, "SHORT"), (1500, "OK"), (4000, "ALERT")])
def test_buffer_status_scale(usd, status):
    result = portfolio.compute_buffer_status(alloc(peso=(usd, 5)), {"rules": [USD_BAND]})
    assert result["status"] == status
    assert result["actual_usd"] == usd
    assert (result["floor_usd"], result["cap_usd"]) == (1000, 2500)
    assert result["bucket"] == "peso"


def test_buffer_status_suspended_is_ok_whatever_the_amount():
    result = portfolio.compute_buffer_status(alloc(peso=(50, 1)), {"rules": [{**USD_BAND, "suspended": True}]})
    assert result["status"] == "OK"
    assert result["suspended"] is True


def test_buffer_status_picks_the_named_cushion_rule():
    other = {**USD_BAND, "id": "other", "bucket": "usd", "floor_usd": 10, "cap_usd": 20}
    plan = {"rules": [other, USD_BAND], "cushion_rule": "band"}
    result = portfolio.compute_buffer_status(alloc(peso=(500, 1), usd=(15, 1)), plan)
    assert result["bucket"] == "peso"
    assert result["status"] == "SHORT"


def test_buffer_status_without_a_band_rule():
    result = portfolio.compute_buffer_status({}, {"rules": [MAX_PCT]})
    assert result["status"] == "OK"
    assert result["bucket"] is None


# ─── Ladder ──────────────────────────────────────────────────────────────────


def test_ladder_target_tier(entries, options):
    value = float(portfolio.query_account_values(entries, options)[LADDER_BUCKET])
    plan = {"ladder": [{"id": "t", "name": "T", "accounts": [LADDER_BUCKET], "target_usd": value * 2}]}
    tier = portfolio.compute_ladder(entries, options, plan)["t"]
    assert tier["kind"] == "target"
    assert tier["current_usd"] == pytest.approx(value, abs=0.01)
    assert tier["gap_usd"] == pytest.approx(value, abs=0.01)
    assert tier["pct_filled"] == pytest.approx(50.0, abs=0.1)


def test_ladder_overfunded_tier_has_no_gap_and_caps_at_100(entries, options):
    plan = {"ladder": [{"id": "t", "accounts": [LADDER_BUCKET], "target_usd": 1}]}
    tier = portfolio.compute_ladder(entries, options, plan)["t"]
    assert tier["gap_usd"] == 0.0
    assert tier["pct_filled"] == 100.0
    assert tier["name"] == "t"


def test_ladder_cap_tier_suspended_has_no_gap(entries, options):
    tier = {"id": "buf", "accounts": [LADDER_BUCKET], "cap_usd": 1_000_000, "rule": "band"}
    live = portfolio.compute_ladder(entries, options, {"ladder": [tier], "rules": [USD_BAND]})["buf"]
    held = portfolio.compute_ladder(entries, options, {"ladder": [tier], "rules": [{**USD_BAND, "suspended": True}]})["buf"]
    assert live["kind"] == "cap" and live["suspended"] is False
    assert live["gap_usd"] > 0
    assert held["suspended"] is True
    assert held["gap_usd"] == 0.0
    assert held["current_usd"] == live["current_usd"]


def test_ladder_account_without_balance_counts_zero(entries, options):
    plan = {"ladder": [{"id": "t", "accounts": ["Assets:Nowhere"], "target_usd": 100}]}
    tier = portfolio.compute_ladder(entries, options, plan)["t"]
    assert tier["current_usd"] == 0 and tier["gap_usd"] == 100


# ─── Milestones ──────────────────────────────────────────────────────────────

LADDER = {"a": {"gap_usd": 300.0}, "b": {"gap_usd": 700.0}, "c": {"gap_usd": 0.0}}


def milestone_plan(rate=100):
    return {
        "savings_rate_usd_mo": rate,
        "milestones": [
            {"id": "m1", "name": "First", "tiers": ["a", "b"]},
            {"id": "m2", "tiers": ["c"]},
            {"id": "m3", "tiers": ["a"]},
        ],
    }


def test_milestone_gap_is_the_sum_of_tier_gaps():
    result = portfolio.compute_milestones(LADDER, milestone_plan())
    assert result["m1"]["gap_usd"] == 1000.0
    assert result["m3"]["gap_usd"] == 300.0
    assert result["m1"]["tiers"] == ["a", "b"]
    assert result["m2"]["name"] == "m2"


def test_milestone_eta_is_gap_over_rate_rounded():
    result = portfolio.compute_milestones(LADDER, milestone_plan(rate=300))
    assert result["m1"]["eta_months"] == round(1000 / 300, 1) == 3.3
    assert result["m3"]["eta_months"] == 1.0


def test_milestone_done_when_no_gap():
    result = portfolio.compute_milestones(LADDER, milestone_plan())
    assert result["m2"]["done"] is True and result["m2"]["eta_months"] == 0.0
    assert result["m1"]["done"] is False


def test_milestone_without_savings_rate_has_no_eta_unless_done():
    result = portfolio.compute_milestones(LADDER, milestone_plan(rate=0))
    assert result["m1"]["eta_months"] is None
    assert result["m2"]["eta_months"] == 0.0


def test_milestone_rate_override_wins_over_plan():
    result = portfolio.compute_milestones(LADDER, milestone_plan(rate=100), monthly_savings_usd=500)
    assert result["m1"]["savings_rate_usd_mo"] == 500
    assert result["m1"]["eta_months"] == 2.0


def test_milestones_are_always_flagged_as_estimates():
    result = portfolio.compute_milestones(LADDER, milestone_plan())
    assert all(m["is_estimate"] is True for m in result.values())


# ─── Targets ─────────────────────────────────────────────────────────────────


def targets_plan(**targets):
    return {"targets": targets}


@pytest.mark.parametrize("pct, arrow", [(30, "down"), (10, "up"), (17, "check")])
def test_reduce_target_arrow(pct, arrow):
    plan = targets_plan(sov={"phase": "reduce", "start_pct": 30, "target_pct_low": 15, "target_pct_high": 20})
    (entry,) = portfolio.compute_targets_progress(alloc(sov=(1, pct)), plan, {})
    assert entry["arrow"] == arrow
    assert entry["arrow_color"] == portfolio.ARROW_GOOD
    assert entry["show_progress_bar"] is True


def test_reduce_target_progress_bar():
    plan = targets_plan(sov={"phase": "reduce", "start_pct": 40, "target_pct_low": 15, "target_pct_high": 20})
    progress = lambda pct: portfolio.compute_targets_progress(alloc(sov=(1, pct)), plan, {})[0]["progress_toward_target"]  # noqa: E731
    assert progress(40) == 0.0
    assert progress(30) == 50.0
    assert progress(20) == 100.0
    assert progress(10) == 100.0
    assert progress(45) == 0.0


def test_reduce_target_without_start_defaults_to_target_high():
    plan = targets_plan(sov={"phase": "reduce", "target_pct_low": 15, "target_pct_high": 20})
    (entry,) = portfolio.compute_targets_progress(alloc(sov=(1, 25)), plan, {})
    assert entry["progress_toward_target"] == 0.0


def test_grow_target_label_follows_the_milestone():
    plan = targets_plan(eq={"phase": "grow", "after_milestone": "m"})
    pending = portfolio.compute_targets_progress(alloc(eq=(1, 10)), plan, {"m": {"name": "Ladder done", "done": False}})[0]
    reached = portfolio.compute_targets_progress(alloc(eq=(1, 10)), plan, {"m": {"name": "Ladder done", "done": True}})[0]
    assert pending["phase_label"] == "grow · after Ladder done (pending)"
    assert reached["phase_label"] == "grow · after Ladder done (reached)"
    assert pending["arrow"] == "up" and pending["show_progress_bar"] is False


def test_grow_target_without_milestone_uses_the_plain_label():
    (entry,) = portfolio.compute_targets_progress(alloc(eq=(1, 10)), targets_plan(eq={"phase": "grow"}), {})
    assert entry["phase_label"] == "grow"


def test_monitor_and_operational_targets():
    plan = {
        "rules": [{**USD_BAND, "suspended": True}],
        "targets": {
            "eq": {"phase": "monitor", "cap_pct": 6},
            "peso": {"phase": "operational", "rule": "band"},
        },
    }
    eq, peso = portfolio.compute_targets_progress(alloc(eq=(50, 7.123), peso=(1234.567, 3)), plan, {})
    assert (eq["arrow"], eq["arrow_color"]) == ("none", portfolio.ARROW_NEUTRAL)
    assert eq["phase_label"] == "monitor · cap 6%"
    assert eq["current_pct"] == 7.1 and eq["current_usd"] is None
    assert peso["phase_label"] == "operational · band suspended"
    assert peso["current_usd"] == 1234.57


def test_operational_target_with_live_band_uses_the_generic_label():
    plan = {"rules": [USD_BAND], "targets": {"peso": {"phase": "operational", "rule": "band"}}}
    (entry,) = portfolio.compute_targets_progress(alloc(peso=(1, 1)), plan, {})
    assert entry["phase_label"] == portfolio.PHASE_LABELS["operational"]


def test_targets_keep_plan_order_and_display_names():
    plan = targets_plan(b={"phase": "grow"}, a={"phase": "grow"})
    result = portfolio.compute_targets_progress(alloc(a=(1, 1)), plan, {})
    assert [r["bucket"] for r in result] == ["b", "a"]
    assert result[0]["display_name"] == "b"
    assert result[1]["display_name"] == "A"
