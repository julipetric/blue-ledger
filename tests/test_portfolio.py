"""Engine computations over the demo ledger: structure, invariants and cross-checks."""

from __future__ import annotations

import copy
from datetime import date

import pytest
from beancount.core import prices
from beanquery import query

from scripts import config, portfolio
from scripts.generate_demo import ASSET_ACCOUNTS, BUCKETS, INSTRUMENT_CURRENCY, PARITY, PLAN, PRICING

INSTRUMENTS = set(INSTRUMENT_CURRENCY) | set(PARITY)


@pytest.fixture(scope="module")
def holdings(entries, options, buckets):
    return portfolio.compute_holdings(entries, options, buckets)


@pytest.fixture(scope="module")
def history(entries, options):
    return portfolio.compute_holdings_history(entries, options)


# ─── Allocation ──────────────────────────────────────────────────────────────


def test_allocation_percentages_sum_to_100(allocation):
    pcts = [v["pct"] for k, v in allocation.items() if k != "_meta"]
    assert sum(pcts) == pytest.approx(100.0, abs=1e-6)


def test_allocation_net_equals_gross_without_liabilities(allocation):
    meta = allocation["_meta"]
    assert meta["leverage_usd"] == 0
    assert meta["net_total_usd"] == pytest.approx(meta["gross_total_usd"])
    assert meta["valuation_date"] == config.DEMO_END


def test_allocation_usd_sums_to_gross_total(allocation):
    total = sum(v["usd"] for k, v in allocation.items() if k != "_meta")
    assert total == pytest.approx(allocation["_meta"]["gross_total_usd"])


def test_allocation_covers_declared_buckets_and_leaves_nothing_unmapped(allocation):
    declared = set(BUCKETS["buckets"])
    assert set(allocation) - {"_meta"} == declared
    assert "unmapped" not in allocation
    for name, bucket in allocation.items():
        if name != "_meta":
            assert bucket["label"] == BUCKETS["buckets"][name]["label"]


def test_every_asset_account_belongs_to_a_bucket(buckets):
    mapped = set(portfolio.account_to_bucket(buckets))
    assert mapped == {account for account, _ in ASSET_ACCOUNTS}


def test_account_missing_from_buckets_falls_under_unmapped(entries, options, plan, buckets, allocation):
    removed = "Assets:Broker:Gamma:MMARS"
    trimmed = copy.deepcopy(buckets)
    trimmed["buckets"]["peso_cushion"]["accounts"].remove(removed)
    result = portfolio.compute_allocation(entries, options, plan, trimmed)

    assert "unmapped" in result
    account_value = portfolio.query_account_values(entries, options)[removed]
    assert result["unmapped"]["usd"] == pytest.approx(float(account_value))
    assert result["peso_cushion"]["usd"] == pytest.approx(allocation["peso_cushion"]["usd"] - float(account_value))
    assert result["_meta"]["gross_total_usd"] == pytest.approx(allocation["_meta"]["gross_total_usd"])


# ─── Holdings ────────────────────────────────────────────────────────────────


def test_holdings_by_type_has_every_declared_type(holdings, buckets):
    declared = {d["type"] for d in buckets["buckets"].values()}
    assert declared <= set(holdings["by_type"])
    assert "unmapped" not in holdings["by_type"]


def test_holdings_by_broker_lists_the_three_brokers(holdings):
    assert set(holdings["by_broker"]) == {"Alpha", "Beta", "Gamma"}
    for name, broker in holdings["by_broker"].items():
        assert broker["accounts"]
        assert all(a.startswith(f"Assets:Broker:{name}:") for a in broker["accounts"])


def test_holdings_totals_match_allocation(holdings, allocation):
    gross = allocation["_meta"]["gross_total_usd"]
    assert sum(b["usd"] for b in holdings["by_broker"].values()) == pytest.approx(gross)
    assert sum(t["usd"] for t in holdings["by_type"].values()) == pytest.approx(gross)


def test_holdings_type_totals_follow_bucket_types(holdings, allocation, buckets):
    for type_name, entry in holdings["by_type"].items():
        expected = sum(
            allocation[name]["usd"] for name, d in buckets["buckets"].items() if d["type"] == type_name
        )
        assert entry["usd"] == pytest.approx(expected)


def test_holdings_type_with_no_holdings_is_present_with_zero(entries, options, buckets):
    extended = copy.deepcopy(buckets)
    extended["buckets"]["empty"] = {"label": "Empty", "type": "nothing", "accounts": []}
    result = portfolio.compute_holdings(entries, options, extended)
    assert result["by_type"]["nothing"] == {"usd": 0.0, "accounts": []}


# ─── Treemap ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def treemap(entries, options):
    return portfolio.compute_treemap(entries, options)


def test_treemap_excludes_cash_accounts(treemap):
    accounts = [child["account"] for broker in treemap for child in broker["children"]]
    assert accounts
    assert not [a for a in accounts if portfolio.is_cash(a)]
    expected = {a for a, _ in ASSET_ACCOUNTS if ":Cash:" not in a}
    assert set(accounts) <= expected


def test_treemap_broker_value_is_sum_of_children_and_sorted(treemap):
    for broker in treemap:
        assert broker["value_usdmep"] == pytest.approx(sum(c["value_usdmep"] for c in broker["children"]), abs=0.02)
        assert all(c["account"].split(":")[2] == broker["name"] for c in broker["children"])
    values = [b["value_usdmep"] for b in treemap]
    assert values == sorted(values, reverse=True)


# ─── Holdings history ────────────────────────────────────────────────────────


def test_holdings_history_shape(history):
    dates = history["dates"]
    assert dates == sorted(dates)
    assert dates[-1] <= config.DEMO_END
    assert set(history["series"]) == INSTRUMENTS
    for series in history["series"].values():
        assert set(series) == {"units", "ars", "usdmep"}
        assert all(len(v) == len(dates) for v in series.values())


def test_holdings_history_matches_beanquery_convert(history, entries, options):
    """Each sampled instrument value equals CONVERT over the entries up to that date."""
    dates = history["dates"]
    sample = [dates[len(dates) // 3], dates[2 * len(dates) // 3], dates[-1]]
    for day in sample:
        index = dates.index(day)
        upto = [e for e in entries if e.date <= date.fromisoformat(day)]
        for commodity, series in history["series"].items():
            for lens, key in (("USDMEP", "usdmep"), ("ARS", "ars")):
                sql = (
                    f"SELECT CONVERT(SUM(position), '{lens}', {day}) AS val "
                    f"WHERE account ~ '^Assets' AND currency = '{commodity}'"
                )
                _, rows = query.run_query(upto, options, sql)
                expected = portfolio.inv_value(rows[0][0]) if rows else None
                actual = series[key][index]
                if actual is None:
                    assert expected is None or expected == 0
                else:
                    assert float(expected) == pytest.approx(actual, abs=0.02, rel=1e-6)


def test_holdings_history_last_point_is_below_the_portfolio_total(history, allocation):
    """Instrument values leave out plain-peso and cash balances, so they sum to less than the total."""
    last = len(history["dates"]) - 1
    instruments = sum(s["usdmep"][last] or 0 for s in history["series"].values())
    assert 0 < instruments < allocation["_meta"]["gross_total_usd"]


# ─── Summary and lens totals ─────────────────────────────────────────────────


def test_summary_shape_and_consistency(entries, options):
    summary = portfolio.compute_summary(entries, options)
    assert set(summary) == {"invested_usd", "current_usd", "gain_usd", "gain_pct", "valuation_date"}
    assert summary["valuation_date"] == config.DEMO_END
    assert summary["invested_usd"] > 0
    assert summary["gain_usd"] == pytest.approx(summary["current_usd"] - summary["invested_usd"], abs=0.011)
    assert summary["gain_pct"] == pytest.approx(summary["gain_usd"] / summary["invested_usd"] * 100, abs=0.01)


def test_summary_current_equals_allocation_gross(entries, options, allocation):
    summary = portfolio.compute_summary(entries, options)
    assert summary["current_usd"] == pytest.approx(allocation["_meta"]["gross_total_usd"], abs=0.01)


def test_lens_totals(entries, options, allocation):
    totals = portfolio.compute_lens_totals(entries, options)
    assert set(totals) == set(portfolio.LENSES)
    assert all(v > 0 for v in totals.values())
    assert totals["USDMEP"] == pytest.approx(allocation["_meta"]["gross_total_usd"], abs=0.01)
    assert totals["USDMEP"] != totals["USDCCL"]
    assert totals["ARS_REAL"] < totals["ARS"]


def test_ars_total_is_usdmep_total_at_the_mep_rate(entries, options):
    totals = portfolio.compute_lens_totals(entries, options)
    price_map = prices.build_price_map(entries)
    _, mep = prices.get_price(price_map, ("USDMEP", "ARS"), date.fromisoformat(config.DEMO_END))
    assert totals["ARS"] == pytest.approx(totals["USDMEP"] * float(mep), rel=1e-3)


def test_compute_totals_matches_summary_and_lens_totals(entries, options):
    totals = portfolio.compute_totals(entries, options)
    lens = portfolio.compute_lens_totals(entries, options)
    assert totals["total_usd_mep"] == lens["USDMEP"]
    assert totals["total_ars"] == lens["ARS"]


# ─── Demo invariants on drift, ladder, milestones, targets ───────────────────


def test_demo_drift_states(allocation, plan):
    states = {r["rule"]: r["state"] for r in portfolio.compute_drift(allocation, plan)}
    assert states["local_equity_cap"] == "alert"
    assert states["sovereign_range"] == "soft"
    assert states["peso_cushion_band"] == "ok"


def test_demo_drift_follows_plan_order(allocation, plan):
    assert [r["rule"] for r in portfolio.compute_drift(allocation, plan)] == [r["id"] for r in PLAN["rules"]]


def test_demo_ladder_matches_generator_targets(ladder):
    assert ladder["core"]["target_usd"] == PLAN["ladder"][0]["target_usd"]
    assert ladder["reserve"]["target_usd"] == PLAN["ladder"][1]["target_usd"]
    assert ladder["peso_buffer"]["kind"] == "cap"
    assert ladder["peso_buffer"]["target_usd"] == PLAN["ladder"][2]["cap_usd"]
    for tier in ladder.values():
        assert tier["gap_usd"] == pytest.approx(max(0.0, tier["target_usd"] - tier["current_usd"]), abs=0.01)
        assert 0 <= tier["pct_filled"] <= 100


def test_demo_milestones(ladder, plan):
    milestones = portfolio.compute_milestones(ladder, plan)
    assert milestones["core_funded"]["done"] is True
    assert milestones["core_funded"]["eta_months"] == 0.0
    assert milestones["ladder_complete"]["done"] is False
    expected_gap = ladder["core"]["gap_usd"] + ladder["reserve"]["gap_usd"]
    assert milestones["ladder_complete"]["gap_usd"] == pytest.approx(expected_gap, abs=0.01)
    rate = PLAN["savings_rate_usd_mo"]
    assert milestones["ladder_complete"]["eta_months"] == round(milestones["ladder_complete"]["gap_usd"] / rate, 1)


def test_demo_targets_progress(allocation, plan, ladder):
    milestones = portfolio.compute_milestones(ladder, plan)
    targets = {t["bucket"]: t for t in portfolio.compute_targets_progress(allocation, plan, milestones)}
    assert list(targets) == list(PLAN["targets"])

    sovereign = targets["sovereign_credit"]
    cfg = PLAN["targets"]["sovereign_credit"]
    assert sovereign["arrow"] == "down"
    expected = (cfg["start_pct"] - allocation["sovereign_credit"]["pct"]) / (cfg["start_pct"] - cfg["target_pct_high"]) * 100
    assert sovereign["progress_toward_target"] == pytest.approx(expected, abs=0.1)

    assert targets["global_equity"]["phase_label"] == "grow · after USD ladder complete (pending)"
    assert targets["peso_cushion"]["current_usd"] == pytest.approx(allocation["peso_cushion"]["usd"], abs=0.01)
    assert targets["local_equity"]["phase_label"] == f"monitor · cap {PLAN['targets']['local_equity']['cap_pct']}%"


def test_demo_buffer_status_is_consistent_with_its_rule(allocation, plan):
    buffer = portfolio.compute_buffer_status(allocation, plan)
    rule = next(r for r in portfolio.compute_drift(allocation, plan) if r["rule"] == plan["cushion_rule"])
    assert buffer["status"] == {"ok": "OK", "warn": "SHORT", "alert": "ALERT"}[rule["state"]]
    assert buffer["actual_usd"] == pytest.approx(rule["actual_usd"], abs=0.01)


# ─── Display, snapshot log and benchmark on the demo ─────────────────────────


def test_display_exposes_bucket_labels_and_notes(buckets, plan):
    display = portfolio.compute_display(buckets, plan)
    assert set(display["buckets"]) == set(BUCKETS["buckets"])
    assert set(display["commodities"]) == set(BUCKETS["display"]["commodities"])
    assert display["notes"] == PLAN["notes"]


def test_display_names_the_real_lens_base_date(buckets, plan):
    display = portfolio.compute_display(buckets, plan, portfolio.load_pricing())
    assert display["lenses"]["real_base_date"] == PRICING["real_lens"]["base_date"]
    assert portfolio.compute_display(buckets, plan)["lenses"]["real_base_date"] is None


def test_demo_benchmark_joins_the_snapshot_log():
    log = portfolio.read_snapshot_log()
    bench = portfolio.compute_benchmark()
    assert [b["date"] for b in bench] == [r["date"] for r in log]
    for row in bench:
        assert row["gap_usd"] == pytest.approx(row["portfolio_usd"] - row["benchmark_usd"], abs=0.011)
    assert bench[-1]["benchmark_usd"] > 0


def test_load_ledger_raises_runtime_error_on_loader_errors(tmp_path):
    broken = tmp_path / "broken.beancount"
    broken.write_text("2024-01-01 open Assets:Foo\n2024-01-02 * \"x\"\n  Assets:Bar 1 USD\n  Assets:Foo\n")
    with pytest.raises(RuntimeError, match="error"):
        portfolio.load_ledger(broken)


def test_load_data_reports_missing_config(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_FILE", str(tmp_path / "missing.yaml"))
    with pytest.raises(RuntimeError, match="config file missing"):
        portfolio.load_data()


def test_portfolio_main_exits_zero(capsys):
    assert portfolio.main() == 0
    assert '"allocation"' in capsys.readouterr().out
