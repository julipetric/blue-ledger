"""Benchmarks on a tiny two-contribution fixture."""

from __future__ import annotations

import json
from datetime import date

import pytest
from beancount import loader

from scripts import lenses, portfolio

PRICES = """
2024-01-01 price USD 1.00 USD_REAL
2024-01-05 price USD 1.00 USD_REAL
2024-01-12 price USD 0.80 USD_REAL
2024-01-01 price EUR 1.25 USD
"""

CFG = lenses.parse({
    "base": "USD", "planning": "USD",
    "lenses": [
        {"id": "USD", "kind": "base"},
        {"id": "EUR", "kind": "rate"},
        {"id": "USD_REAL", "kind": "real", "base_date": "2024-01-01", "index_base": 100},
    ],
    "benchmarks": [
        {"id": "inflation", "kind": "inflation"},
        {"id": "cash", "kind": "cash"},
        {"id": "street", "kind": "cash", "column": "street"},
    ],
})


@pytest.fixture(scope="module")
def entries():
    loaded, errors, _ = loader.load_string(PRICES)
    assert not errors
    return loaded


@pytest.fixture
def files(tmp_path):
    log = tmp_path / "log.jsonl"
    days = {"2024-01-01": 0.0, "2024-01-05": 1200.0, "2024-01-12": 3900.0, "2024-01-20": 4000.0}
    log.write_text("".join(
        json.dumps({"date": d, "totals": {"USD": v, "EUR": v / 1.25}, "source": "pipeline"}) + "\n"
        for d, v in days.items()), encoding="utf-8")
    history = tmp_path / "fx.csv"
    # 2024-01-06 is a Saturday: a contribution on it converts at Friday's rate.
    history.write_text("date,street\n2024-01-02,100\n2024-01-05,100\n2024-01-10,200\n", encoding="utf-8")
    contributions = tmp_path / "contrib.csv"
    contributions.write_text(
        "date,cumulative,source\n2024-01-02,1000,ledger\n2024-01-10,3000,ledger\n", encoding="utf-8")
    return log, history, contributions


def series(entries, files, plan, key="benchmark"):
    return [r[key] for r in portfolio.compute_benchmark(entries, plan, CFG, *files)]


def test_inflation_grows_each_contribution_with_the_price_index(entries, files):
    # 1000 at an index of 1.00; 2000 more at 1.00; from the 12th the index is 1.25 higher.
    assert series(entries, files, {"benchmark": "inflation"}) == [0.0, 1000.0, 3750.0, 3750.0]


def test_rows_carry_portfolio_benchmark_and_gap(entries, files):
    rows = portfolio.compute_benchmark(entries, {"benchmark": "inflation"}, CFG, *files)
    assert rows[2] == {"date": "2024-01-12", "portfolio": 3900.0, "benchmark": 3750.0, "gap": 150.0}


def test_the_first_declared_benchmark_is_the_default(entries, files):
    assert series(entries, files, {}) == series(entries, files, {"benchmark": "inflation"})


def test_cash_keeps_contributions_as_they_were(entries, files):
    assert series(entries, files, {"benchmark": "cash"}) == [0.0, 1000.0, 3000.0, 3000.0]


def test_base_benchmarks_are_expressed_in_the_planning_lens(entries, files):
    plan = {"benchmark": "cash", "planning_lens": "EUR"}
    assert series(entries, files, plan) == [0.0, 800.0, 2400.0, 2400.0]
    assert series(entries, files, plan, "portfolio") == [0.0, 960.0, 3120.0, 3200.0]


@pytest.mark.parametrize("planning", ["USD", "EUR"])
def test_a_rate_history_freezes_each_contribution_into_planning_units(entries, files, planning):
    # 1000 at 100 = 10 units; 2000 more at 200 = 10 units more.
    plan = {"benchmark": "street", "planning_lens": planning}
    assert series(entries, files, plan) == [0.0, 10.0, 20.0, 20.0]


def test_a_withdrawal_subtracts_at_its_own_rate(entries, files):
    files[2].write_text("date,cumulative,source\n2024-01-02,1000,ledger\n2024-01-10,0,ledger\n", encoding="utf-8")
    assert series(entries, files, {"benchmark": "street"}) == [0.0, 10.0, 5.0, 5.0]


def test_a_contribution_without_a_rate_never_enters(entries, files):
    files[2].write_text("date,cumulative,source\n2023-06-01,500,import\n2024-01-02,1000,ledger\n", encoding="utf-8")
    assert series(entries, files, {"benchmark": "street"})[1] == 5.0


def test_records_without_the_planning_lens_are_left_out(entries, files):
    with files[0].open("a", encoding="utf-8") as f:
        f.write(json.dumps({"date": "2024-02-01", "totals": {"EUR": 1.0}, "source": "import"}) + "\n")
    assert len(series(entries, files, {})) == 4


def test_missing_inputs_give_an_empty_series(entries, tmp_path):
    missing = (tmp_path / "a.jsonl", tmp_path / "b.csv", tmp_path / "c.csv")
    assert portfolio.compute_benchmark(entries, {}, CFG, *missing) == []


@pytest.mark.parametrize("offset, found", [(0, True), (1, True), (3, True), (4, False)])
def test_rate_lookback_window(offset, found):
    day = date.fromordinal(date(2024, 1, 5).toordinal() + offset).isoformat()
    assert portfolio.rate_on(day, {"2024-01-05": 100.0}) == (100.0 if found else None)


def test_readers_skip_malformed_rows(tmp_path):
    history = tmp_path / "fx.csv"
    history.write_text("date,street\n2024-01-02,100\n2024-01-03,abc\n,\n", encoding="utf-8")
    assert portfolio.load_rate_history("street", history) == {"2024-01-02": 100.0}
    contributions = tmp_path / "c.csv"
    contributions.write_text("date,cumulative,source\n2024-02-01,50,ledger\nbad,1,x\n2024-01-01,10,import\n", encoding="utf-8")
    assert portfolio.read_contribution_events(contributions) == [("2024-01-01", 10.0), ("2024-02-01", 50.0)]


def test_snapshot_log_reader_sorts_and_skips_bad_lines(tmp_path):
    log = tmp_path / "log.jsonl"
    log.write_text('{"date": "2024-02-01"}\nnot json\n\n{"date": "2024-01-01"}\n', encoding="utf-8")
    assert [r["date"] for r in portfolio.read_snapshot_log(log)] == ["2024-01-01", "2024-02-01"]


# ─── A book's own series ──────────────────────────────────────────────────────

BOOK = PRICES + """
2024-01-01 open Assets:Bank USD
2024-01-01 open Income:Contributions USD
2024-01-15 * "Contribution" ^contribution
  Assets:Bank  1000 USD
  Income:Contributions
2024-02-20 * "Contribution" ^contribution
  Assets:Bank  500 USD
  Income:Contributions
2024-02-25 * "Not a contribution"
  Assets:Bank  7 USD
  Income:Other
"""


def book(text=BOOK):
    loaded, errors, options = loader.load_string(text)
    assert not [e for e in errors if "Income:Other" not in str(e)]
    return loaded, options


@pytest.fixture
def valued(monkeypatch):
    monkeypatch.setenv("VALUATION_DATE", "2024-03-10")


def book_series(plan, key="benchmark"):
    entries, options = book()
    return [(r["date"], r[key]) for r in portfolio.compute_book_benchmark(entries, options, plan, CFG)]


def test_a_book_is_sampled_at_each_month_end_and_the_valuation_date(valued):
    assert [d for d, _ in book_series({"benchmark": "cash"})] == ["2024-01-31", "2024-02-29", "2024-03-10"]


def test_a_books_contributions_are_its_contribution_postings(valued):
    assert [v for _, v in book_series({"benchmark": "cash"})] == [1000.0, 1500.0, 1500.0]
    assert [v for _, v in book_series({"benchmark": "cash"}, "portfolio")][-1] == 1507.0


def test_a_books_series_follows_the_planning_lens_and_the_benchmark(valued):
    assert [v for _, v in book_series({"benchmark": "cash", "planning_lens": "EUR"})] == [800.0, 1200.0, 1200.0]
    # 1000 and 500 at an index of 0.80 grow back to the base at that index: 1500 at the end
    assert [v for _, v in book_series({"benchmark": "inflation"})][-1] == 1500.0


def test_a_book_without_contributions_has_no_series(valued):
    entries, options = book(PRICES + "2024-01-01 open Assets:Bank USD\n")
    assert portfolio.compute_book_benchmark(entries, options, {}, CFG) == []


def test_contributions_after_the_valuation_date_are_not_counted(monkeypatch):
    monkeypatch.setenv("VALUATION_DATE", "2024-02-01")
    assert book_series({"benchmark": "cash"}) == [("2024-01-31", 1000.0), ("2024-02-01", 1000.0)]


def test_a_books_portfolio_series_equals_a_query_per_sample_day(monkeypatch):
    # Each sample is the planning-lens total of the entries up to that day, the number
    # available_lens_totals gives for the same entries and date.
    from scripts import vault, views

    journal = vault.seed("demo")
    monkeypatch.setenv("VALUATION_DATE", "2026-11-30")
    entries, _, options = loader.load_string(journal)
    data = views.Data(entries=entries, options=options, **{k: v for k, v in vars(views.load()).items()
                                                          if k not in ("entries", "options", "from_files")})
    series = portfolio.compute_book_benchmark(entries, options, data.plan, data.cfg)
    lens = portfolio.planning_lens(data.plan, data.cfg)
    assert len(series) > 12
    for row in series:
        day = date.fromisoformat(row["date"])
        held = [e for e in entries if e.date <= day]
        expected = portfolio.available_lens_totals(held, options, (lens,), as_of=row["date"])
        assert row["portfolio"] == expected[lens], row["date"]
