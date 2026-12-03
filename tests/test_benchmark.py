"""The blue-dollar benchmark on a tiny two-contribution fixture."""

from __future__ import annotations

import json
from datetime import date

import pytest

from scripts import portfolio


@pytest.fixture
def files(tmp_path):
    log = tmp_path / "log.jsonl"
    records = [
        {"date": "2024-01-01", "total_usd_mep": 0.0, "total_ars": 0.0, "source": "pipeline"},
        {"date": "2024-01-05", "total_usd_mep": 12.0, "total_ars": 1200.0, "source": "pipeline"},
        {"date": "2024-01-12", "total_usd_mep": 25.5, "total_ars": 5100.0, "source": "pipeline"},
        {"date": "2024-01-20", "total_usd_mep": 40.0, "total_ars": 8000.0, "source": "pipeline"},
    ]
    log.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
    fx = tmp_path / "fx.csv"
    # 2024-01-06 is a Saturday: its contribution converts at Friday's rate.
    fx.write_text("date,blue_sell\n2024-01-02,100\n2024-01-05,100\n2024-01-10,200\n2024-01-12,200\n", encoding="utf-8")
    contributions = tmp_path / "contrib.csv"
    contributions.write_text(
        "date,cumulative_ars,source\n2024-01-02,1000,ledger\n2024-01-10,3000,ledger\n", encoding="utf-8"
    )
    return log, fx, contributions


def test_benchmark_freezes_each_contribution_at_its_blue_rate(files):
    log, fx, contributions = files
    result = portfolio.compute_benchmark(log, fx, contributions)
    # 1000 ARS at 100 = 10 USD; 2000 ARS more at 200 = 10 USD more.
    assert [r["benchmark_usd"] for r in result] == [0.0, 10.0, 20.0, 20.0]
    assert [r["portfolio_usd"] for r in result] == [0.0, 12.0, 25.5, 40.0]
    assert [r["gap_usd"] for r in result] == [0.0, 2.0, 5.5, 20.0]
    assert [r["date"] for r in result] == ["2024-01-01", "2024-01-05", "2024-01-12", "2024-01-20"]


def test_benchmark_withdrawal_subtracts_at_its_own_rate(files):
    log, fx, contributions = files
    contributions.write_text(
        "date,cumulative_ars,source\n2024-01-02,1000,ledger\n2024-01-10,0,ledger\n", encoding="utf-8"
    )
    result = portfolio.compute_benchmark(log, fx, contributions)
    # +10 USD, then -1000 ARS at 200 = -5 USD.
    assert [r["benchmark_usd"] for r in result] == [0.0, 10.0, 5.0, 5.0]


def test_benchmark_skips_a_contribution_without_a_rate(files):
    log, fx, contributions = files
    contributions.write_text(
        "date,cumulative_ars,source\n2023-06-01,500,import\n2024-01-02,1000,ledger\n", encoding="utf-8"
    )
    result = portfolio.compute_benchmark(log, fx, contributions)
    # The first row has no blue rate within 3 days; its amount never enters the benchmark.
    assert result[1]["benchmark_usd"] == 5.0


def test_benchmark_with_missing_inputs_is_empty_or_flat(tmp_path):
    assert portfolio.compute_benchmark(tmp_path / "no.jsonl", tmp_path / "no.csv", tmp_path / "no2.csv") == []


@pytest.mark.parametrize("offset, found", [(0, True), (1, True), (3, True), (4, False)])
def test_blue_rate_lookback_window(offset, found):
    rates = {"2024-01-05": 100.0}
    day = date(2024, 1, 5).toordinal() + offset
    result = portfolio.blue_rate_on(date.fromordinal(day).isoformat(), rates)
    assert (result == 100.0) is found
    assert (result is None) is (not found)


def test_blue_rates_and_contribution_readers_skip_malformed_rows(tmp_path):
    fx = tmp_path / "fx.csv"
    fx.write_text("date,blue_sell\n2024-01-02,100\n2024-01-03,abc\n,\n", encoding="utf-8")
    assert portfolio.load_blue_rates(fx) == {"2024-01-02": 100.0}
    contributions = tmp_path / "c.csv"
    contributions.write_text("date,cumulative_ars,source\n2024-02-01,50,ledger\nbad,1,x\n2024-01-01,10,import\n", encoding="utf-8")
    assert portfolio.read_contribution_events(contributions) == [("2024-01-01", 10.0), ("2024-02-01", 50.0)]


def test_snapshot_log_reader_sorts_and_skips_bad_lines(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"date": "2024-02-01"}\nnot json\n\n{"date": "2024-01-01"}\n', encoding="utf-8")
    assert [r["date"] for r in portfolio.read_snapshot_log(log)] == ["2024-01-01", "2024-02-01"]
