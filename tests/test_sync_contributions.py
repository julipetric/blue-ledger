"""The contributions CSV is rebuilt from ledger postings after the import anchor."""

from __future__ import annotations

import csv

import pytest

from scripts import config, sync_contributions as sync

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
IMPORT_ROWS = "date,cumulative_ars,source\n2022-06-01,1000.00,import\n2024-01-01,5000.00,import\n"


@pytest.fixture
def files(tmp_path):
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


def test_rows_after_the_anchor_are_rebuilt_with_sign_flipped_and_usd_at_blue(files, capsys):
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
    ]
    # anchor 5000; +1000 ARS; +10 USD at 200 = 2000; -300 withdrawal; +50 on the weekend.
    assert [float(r["cumulative_ars"]) for r in result[2:]] == [6000.0, 8000.0, 7700.0, 7750.0]


def test_posting_without_a_rate_within_three_days_is_skipped_with_a_warning(files, capsys):
    ledger, fx, out = files
    sync.sync_contributions(out, fx, ledger)
    assert "2024-01-20" not in {r["date"] for r in rows(out)}
    assert "no blue rate within 3 days of 2024-01-20" in capsys.readouterr().out


def test_skipped_posting_enters_once_its_rate_exists(files):
    ledger, fx, out = files
    sync.sync_contributions(out, fx, ledger)
    fx.write_text(FX + "2024-01-19,400\n", encoding="utf-8")
    assert sync.sync_contributions(out, fx, ledger) == 1
    assert rows(out)[-1]["date"] == "2024-01-20"
    assert float(rows(out)[-1]["cumulative_ars"]) == 7850.0


def test_second_run_changes_nothing(files):
    ledger, fx, out = files
    assert sync.sync_contributions(out, fx, ledger) == 4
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
    cumulative = [float(r["cumulative_ars"]) for r in rows(out) if r["source"] == "ledger"]
    assert cumulative == [6000.0, 6200.0, 8200.0, 7900.0, 7950.0]


def test_import_rows_are_kept_unchanged(files):
    ledger, fx, out = files
    sync.sync_contributions(out, fx, ledger)
    assert out.read_text(encoding="utf-8").startswith(IMPORT_ROWS)


def test_without_an_anchor_every_posting_counts(files):
    ledger, fx, out = files
    out.unlink()
    fx.write_text(FX + "2023-12-29,100\n", encoding="utf-8")
    sync.sync_contributions(out, fx, ledger)
    assert [float(r["cumulative_ars"]) for r in rows(out)] == [500.0, 1500.0, 3500.0, 3200.0, 3250.0]


def test_ledger_with_errors_raises_instead_of_writing(files):
    ledger, fx, out = files
    ledger.write_text("2024-01-01 * \"x\"\n  Assets:Nope  1 ARS\n  Income:Contributions\n", encoding="utf-8")
    before = out.read_bytes()
    with pytest.raises(RuntimeError, match="error"):
        sync.sync_contributions(out, fx, ledger)
    assert out.read_bytes() == before


def test_demo_contributions_csv_equals_what_sync_produces(tmp_path):
    out = tmp_path / "contributions.csv"
    written = sync.sync_contributions(out)
    demo = config.contributions_csv()
    assert written == len(rows(demo))
    assert out.read_bytes() == demo.read_bytes()
    assert sync.sync_contributions(out) == 0


def test_demo_cumulative_series_is_non_decreasing_for_a_contribution_only_ledger():
    cumulative = [float(r["cumulative_ars"]) for r in rows(config.contributions_csv())]
    assert cumulative == sorted(cumulative)
