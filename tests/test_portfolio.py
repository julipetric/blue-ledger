"""Engine computations over the demo ledger: structure, invariants and cross-checks."""

from __future__ import annotations

import copy
from datetime import date

import pytest
from beancount.core import prices
from beanquery import query

from scripts import config, portfolio
from scripts.generate_demo import ASSET_ACCOUNTS, BUCKETS, INSTRUMENT_CURRENCY, PARITY, PLAN

INSTRUMENTS = set(INSTRUMENT_CURRENCY) | set(PARITY)
ENABLED = ("USD", "EUR", "USD_REAL")


@pytest.fixture(scope="module")
def holdings(entries, options, plan, buckets, cfg):
    return portfolio.compute_holdings(entries, options, plan, buckets, cfg)


@pytest.fixture(scope="module")
def history(entries, options, plan, cfg):
    return portfolio.compute_holdings_history(entries, options, plan, cfg)


# ─── Allocation ──────────────────────────────────────────────────────────────


def test_allocation_percentages_sum_to_100(allocation):
    pcts = [v["pct"] for k, v in allocation.items() if k != "_meta"]
    assert sum(pcts) == pytest.approx(100.0, abs=1e-6)


def test_allocation_net_equals_gross_without_liabilities(allocation):
    meta = allocation["_meta"]
    assert meta["leverage"] == 0 and meta["lens"] == "USD"
    assert meta["net_total"] == pytest.approx(meta["gross_total"])
    assert meta["valuation_date"] == config.DEMO_END


def test_allocation_values_sum_to_gross_total(allocation):
    total = sum(v["value"] for k, v in allocation.items() if k != "_meta")
    assert total == pytest.approx(allocation["_meta"]["gross_total"])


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


def test_account_missing_from_buckets_falls_under_unmapped(entries, options, plan, buckets, cfg, allocation):
    removed = "Assets:Broker:Gamma:FixedTerm:USD"
    trimmed = copy.deepcopy(buckets)
    trimmed["buckets"]["dollar_reserve"]["accounts"].remove(removed)
    result = portfolio.compute_allocation(entries, options, plan, trimmed, cfg)

    assert "unmapped" in result
    value = float(portfolio.query_account_values(entries, options, "USD")[removed])
    assert result["unmapped"]["value"] == pytest.approx(value)
    assert result["dollar_reserve"]["value"] == pytest.approx(allocation["dollar_reserve"]["value"] - value)
    assert result["_meta"]["gross_total"] == pytest.approx(allocation["_meta"]["gross_total"])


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
    gross = allocation["_meta"]["gross_total"]
    assert sum(b["value"] for b in holdings["by_broker"].values()) == pytest.approx(gross)
    assert sum(t["value"] for t in holdings["by_type"].values()) == pytest.approx(gross)


def test_holdings_type_totals_follow_bucket_types(holdings, allocation, buckets):
    for type_name, entry in holdings["by_type"].items():
        expected = sum(
            allocation[name]["value"] for name, d in buckets["buckets"].items() if d["type"] == type_name
        )
        assert entry["value"] == pytest.approx(expected)


def test_holdings_type_with_no_holdings_is_present_with_zero(entries, options, plan, buckets, cfg):
    extended = copy.deepcopy(buckets)
    extended["buckets"]["empty"] = {"label": "Empty", "type": "nothing", "accounts": []}
    result = portfolio.compute_holdings(entries, options, plan, extended, cfg)
    assert result["by_type"]["nothing"] == {"value": 0.0, "accounts": []}


# ─── Treemap ─────────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def treemap(entries, options, plan, cfg):
    return portfolio.compute_treemap(entries, options, plan, cfg)


def test_treemap_excludes_cash_accounts(treemap):
    accounts = [child["account"] for broker in treemap for child in broker["children"]]
    assert accounts
    assert not [a for a in accounts if portfolio.is_cash(a)]
    assert set(accounts) <= {a for a, _ in ASSET_ACCOUNTS if ":Cash:" not in a}


def test_treemap_broker_value_is_sum_of_children_and_sorted(treemap):
    for broker in treemap:
        assert set(broker["values"]) == set(ENABLED)
        for lens in ENABLED:
            total = sum(c["values"][lens] for c in broker["children"])
            assert broker["values"][lens] == pytest.approx(total, abs=0.05)
        assert all(c["account"].split(":")[2] == broker["name"] for c in broker["children"])
    values = [b["values"]["USD"] for b in treemap]
    assert values == sorted(values, reverse=True)


# ─── Holdings history ────────────────────────────────────────────────────────


def test_holdings_history_shape(history):
    dates = history["dates"]
    assert dates == sorted(dates)
    assert dates[0] == config.DEMO_START and dates[-1] == config.DEMO_END
    assert set(history["series"]) == INSTRUMENTS
    for series in history["series"].values():
        assert set(series) == {"units", "values"}
        assert set(series["values"]) == set(ENABLED)
        assert all(len(v) == len(dates) for v in (series["units"], *series["values"].values()))


def test_holdings_history_matches_beanquery_convert(history, entries, options):
    """Each sampled instrument value equals CONVERT over the entries up to that date."""
    dates = history["dates"]
    for day in (dates[len(dates) // 3], dates[2 * len(dates) // 3], dates[-1]):
        index = dates.index(day)
        upto = [e for e in entries if e.date <= date.fromisoformat(day)]
        for commodity, series in history["series"].items():
            for lens in ENABLED:
                sql = (
                    f"SELECT CONVERT(SUM(position), '{lens}', {day}) AS val "
                    f"WHERE account ~ '^Assets' AND currency = '{commodity}'"
                )
                _, rows = query.run_query(upto, options, sql)
                expected = portfolio.converted(rows[0][0], lens, day) if rows else None
                actual = series["values"][lens][index]
                if actual is None:
                    assert expected is None or expected == 0
                else:
                    assert float(expected) == pytest.approx(actual, abs=0.02, rel=1e-6)


def test_holdings_history_last_point_is_below_the_portfolio_total(history, allocation):
    """Instrument values leave out cash balances, so they sum to less than the total."""
    instruments = sum(s["values"]["USD"][-1] or 0 for s in history["series"].values())
    assert 0 < instruments < allocation["_meta"]["gross_total"]


# ─── Summary and lens totals ─────────────────────────────────────────────────


def test_summary_shape_and_consistency(entries, options, allocation):
    summary = portfolio.compute_summary(entries, options, "USD")
    assert set(summary) == {"lens", "invested", "current", "gain", "gain_pct", "valuation_date"}
    assert summary["valuation_date"] == config.DEMO_END
    assert summary["invested"] > 0
    assert summary["gain"] == pytest.approx(summary["current"] - summary["invested"], abs=0.011)
    assert summary["gain_pct"] == pytest.approx(summary["gain"] / summary["invested"] * 100, abs=0.01)
    assert summary["current"] == pytest.approx(allocation["_meta"]["gross_total"], abs=0.01)


def test_lens_totals_relate_by_the_days_rates(entries, options, cfg, allocation):
    totals = portfolio.compute_lens_totals(entries, options, cfg.ids)
    assert set(totals) == {"USD", "EUR", "GBP", "USD_REAL"}
    assert totals["USD"] == pytest.approx(allocation["_meta"]["gross_total"], abs=0.01)
    price_map = prices.build_price_map(entries)
    end = date.fromisoformat(config.DEMO_END)
    for lens in ("EUR", "GBP"):
        _, rate = prices.get_price(price_map, (lens, "USD"), end)
        assert totals[lens] * float(rate) == pytest.approx(totals["USD"], rel=1e-4)
    assert totals["USD_REAL"] < totals["USD"]


# ─── Demo drift and targets ──────────────────────────────────────────────────


def test_demo_drift_follows_plan_order(allocation, plan, cfg):
    assert [r["rule"] for r in portfolio.compute_drift(allocation, plan, cfg)] == [r["id"] for r in PLAN["rules"]]


def test_demo_targets_progress(allocation, plan, entries, options, cfg):
    goals = portfolio.compute_goals(entries, options, plan, cfg)
    targets = {t["bucket"]: t for t in portfolio.compute_targets_progress(allocation, plan, goals)}
    assert list(targets) == list(PLAN["targets"])

    bonds, spec = targets["bonds"], PLAN["targets"]["bonds"]
    assert bonds["arrow"] == "down"
    span = spec["start_pct"] - spec["target_pct_high"]
    expected = (spec["start_pct"] - allocation["bonds"]["pct"]) / span * 100
    assert bonds["progress_toward_target"] == pytest.approx(expected, abs=0.1)
    assert targets["global_equity"]["phase_label"] == "grow · after Home deposit (pending)"
    assert targets["euro_reserve"]["current_value"] == pytest.approx(allocation["euro_reserve"]["value"], abs=0.01)


# ─── Display, snapshot log and benchmark on the demo ─────────────────────────


def test_display_describes_lenses_benchmark_and_buckets(buckets, plan, cfg):
    display = portfolio.compute_display(buckets, plan, cfg)
    assert display["planning"] == "USD"
    assert [l["id"] for l in display["lenses"]] == list(ENABLED)
    assert display["lenses"][2]["label"] == "Dollars of Jan 2023"
    assert display["benchmark"] == {"id": "inflation", "kind": "inflation", "label": "US inflation"}
    assert set(display["buckets"]) == set(BUCKETS["buckets"])
    assert set(display["commodities"]) == set(BUCKETS["display"]["commodities"])
    assert display["notes"] == PLAN["notes"]


def test_demo_benchmark_joins_the_snapshot_log(entries, plan, cfg):
    log = portfolio.read_snapshot_log()
    bench = portfolio.compute_benchmark(entries, plan, cfg)
    assert [b["date"] for b in bench] == [r["date"] for r in log]
    for row in bench:
        assert row["gap"] == pytest.approx(row["portfolio"] - row["benchmark"], abs=0.011)
    assert bench[-1]["benchmark"] > 0


def test_load_ledger_raises_runtime_error_on_loader_errors(tmp_path):
    broken = tmp_path / "broken.beancount"
    broken.write_text('2024-01-01 open Assets:Foo\n2024-01-02 * "x"\n  Assets:Bar 1 USD\n  Assets:Foo\n')
    with pytest.raises(RuntimeError, match="error"):
        portfolio.load_ledger(broken)


def test_load_data_reports_missing_config(monkeypatch, tmp_path):
    monkeypatch.setenv("PLAN_FILE", str(tmp_path / "missing.yaml"))
    with pytest.raises(RuntimeError, match="config file missing"):
        portfolio.load_data()


def test_portfolio_main_exits_zero(capsys):
    assert portfolio.main() == 0
    assert '"allocation"' in capsys.readouterr().out
