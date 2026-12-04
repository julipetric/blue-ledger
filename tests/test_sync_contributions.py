"""The contributions CSV is rebuilt from ledger postings after the import anchor."""

from __future__ import annotations

import csv

import pytest

from scripts import config, lenses, sync_contributions as sync
from tests import argentina

LEDGER = """\
2020-01-01 open Assets:Cash
2020-01-01 open Income:Contributions

2023-12-30 * "before the anchor"
  Assets:Cash   500 ARS
  Income:Contributions

2024-01-02 * "ARS contribution"
  Assets:Cash   1000 ARS
  Income:Contributions

2024-01-03 * "USD contribution"
  Assets:Cash   10 USD
  Income:Contributions

2024-01-04 * "withdrawal"
  Assets:Cash   -300 ARS
  Income:Contributions

2024-01-06 * "saturday, priced at Thursday"
  Assets:Cash   50 ARS
  Income:Contributions

2024-01-20 * "no rate nearby"
  Assets:Cash   100 ARS
  Income:Contributions
"""

FX = "date,blue_sell\n2024-01-02,100\n2024-01-03,200\n2024-01-04,200\n"
IMPORT_ROWS = "date,cumulative,source\n2022-06-01,1000.00,import\n2024-01-01,5000.00,import\n"


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setenv("LENSES_FILE", str(argentina.PRESET))
    ledger = tmp_path / "main.beancount"
    ledger.write_text(LEDGER, encoding="utf-8")
    fx = tmp_path / "fx.csv"
    fx.write_text(FX, encoding="utf-8")
    out = tmp_path / "contributions.csv"
    out.write_text(IMPORT_ROWS, encoding="utf-8")
    return ledger, fx, out


def rows(path):
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_rows_after_the_anchor_are_rebuilt_with_sign_flipped_and_dollars_at_the_history_rate(files):
    ledger, fx, out = files
    sync.sync_contributions(out, fx, ledger)
    result = rows(out)

    assert [(r["date"], r["source"]) for r in result] == [
        ("2022-06-01", "import"),
        ("2024-01-01", "import"),
        ("2024-01-02", "ledger"),
        ("2024-01-03", "ledger"),
        ("2024-01-04", "ledger"),
        ("2024-01-06", "ledger"),
        ("2024-01-20", "ledger"),
    ]
    # anchor 5000; +1000; +10 dollars at 200 = 2000; -300 withdrawal; +50; +100.
    assert [float(r["cumulative"]) for r in result[2:]] == [6000.0, 8000.0, 7700.0, 7750.0, 7850.0]


LATE_DOLLARS = '\n2024-01-20 * "dollars, no rate nearby"\n  Assets:Cash   1 USD\n  Income:Contributions\n'


def test_a_dollar_posting_without_a_rate_within_three_days_is_skipped_with_a_warning(files, capsys):
    ledger, fx, out = files
    ledger.write_text(LEDGER + LATE_DOLLARS, encoding="utf-8")
    sync.sync_contributions(out, fx, ledger)
    assert [r["date"] for r in rows(out)].count("2024-01-20") == 1  # the base currency one
    assert "no rate for 2024-01-20" in capsys.readouterr().out


def test_skipped_posting_enters_once_its_rate_exists(files):
    ledger, fx, out = files
    ledger.write_text(LEDGER + LATE_DOLLARS, encoding="utf-8")
    sync.sync_contributions(out, fx, ledger)
    fx.write_text(FX + "2024-01-19,400\n", encoding="utf-8")
    assert sync.sync_contributions(out, fx, ledger) == 1
    assert float(rows(out)[-1]["cumulative"]) == 8250.0


def test_second_run_changes_nothing(files):
    ledger, fx, out = files
    assert sync.sync_contributions(out, fx, ledger) == 5
    settled = out.read_bytes()
    assert sync.sync_contributions(out, fx, ledger) == 0
    assert out.read_bytes() == settled


def test_a_late_recorded_past_contribution_lands_in_place(files):
    ledger, fx, out = files
    sync.sync_contributions(out, fx, ledger)
    ledger.write_text(
        LEDGER + '\n2024-01-02 * "recorded late"\n  Assets:Cash   200 ARS\n  Income:Contributions\n',
        encoding="utf-8",
    )
    assert sync.sync_contributions(out, fx, ledger) > 0
    cumulative = [float(r["cumulative"]) for r in rows(out) if r["source"] == "ledger"]
    assert cumulative == [6000.0, 6200.0, 8200.0, 7900.0, 7950.0, 8050.0]


def test_import_rows_are_kept_unchanged(files):
    ledger, fx, out = files
    sync.sync_contributions(out, fx, ledger)
    assert out.read_text(encoding="utf-8").startswith(IMPORT_ROWS)


def test_without_an_anchor_every_posting_counts(files):
    ledger, fx, out = files
    out.unlink()
    sync.sync_contributions(out, fx, ledger)
    assert [float(r["cumulative"]) for r in rows(out)] == [500.0, 1500.0, 3500.0, 3200.0, 3250.0, 3350.0]


def test_ledger_with_errors_raises_instead_of_writing(files):
    ledger, fx, out = files
    ledger.write_text("2024-01-01 * \"x\"\n  Assets:Nope  1 ARS\n  Income:Contributions\n", encoding="utf-8")
    before = out.read_bytes()
    with pytest.raises(RuntimeError, match="error"):
        sync.sync_contributions(out, fx, ledger)
    assert out.read_bytes() == before


def test_other_currencies_convert_at_the_price_of_their_date(tmp_path, capsys):
    ledger = tmp_path / "main.beancount"
    ledger.write_text("""\
2020-01-01 open Assets:Cash
2020-01-01 open Income:Contributions
2024-01-05 price EUR 1.20 USD
2024-01-12 price EUR 1.10 USD

2024-01-02 * "before any price"
  Assets:Cash   10 EUR
  Income:Contributions

2024-01-08 * "euros"
  Assets:Cash   100 EUR
  Income:Contributions

2024-01-13 * "dollars"
  Assets:Cash   50 USD
  Income:Contributions
""", encoding="utf-8")
    cfg = lenses.parse({"base": "USD", "lenses": [{"id": "USD", "kind": "base"}, {"id": "EUR", "kind": "rate"}],
                        "benchmarks": [{"id": "cash", "kind": "cash"}]})
    out = tmp_path / "c.csv"
    sync.sync_contributions(out, tmp_path / "none.csv", ledger, cfg)
    assert [(r["date"], float(r["cumulative"])) for r in rows(out)] == [("2024-01-08", 120.0), ("2024-01-13", 170.0)]
    assert "no rate for 2024-01-02" in capsys.readouterr().out


def test_demo_contributions_csv_equals_what_sync_produces(tmp_path):
    out = tmp_path / "contributions.csv"
    written = sync.sync_contributions(out)
    demo = config.contributions_csv()
    assert written == len(rows(demo))
    assert out.read_bytes() == demo.read_bytes()
    assert sync.sync_contributions(out) == 0


def test_demo_cumulative_series_is_non_decreasing_for_a_contribution_only_ledger():
    cumulative = [float(r["cumulative"]) for r in rows(config.contributions_csv())]
    assert cumulative == sorted(cumulative)
