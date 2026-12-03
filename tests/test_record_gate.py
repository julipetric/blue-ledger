"""The validation gate: valid drafts append, invalid ones leave the journal byte-identical."""

from __future__ import annotations

import pytest
from beancount import loader
from beancount.core import data as bdata

from scripts import config, record

VALID_BUY = """\
2026-11-30 * "Buy GLBX on Alpha" ^buy
  Assets:Broker:Alpha:GLBX                 2 GLBX {7000.00 ARS}
  Equity:Funding:Alpha
"""

UNBALANCED = """\
2026-11-30 * "Unbalanced"
  Assets:Broker:Alpha:GLBX                 2 GLBX {7000.00 ARS}
  Equity:Funding:Alpha                     5.00 ARS
"""

UNKNOWN_ACCOUNT = """\
2026-11-30 * "Unknown account"
  Assets:Broker:Zeta:GLBX                  2 GLBX {7000.00 ARS}
  Equity:Funding:Alpha
"""


@pytest.fixture
def year_path(ledger_copy):
    return ledger_copy / "ledger" / "2026.beancount"


@pytest.fixture
def draft(tmp_path):
    def make(text: str):
        path = tmp_path / "draft.beancount"
        path.write_text(text, encoding="utf-8")
        return path
    return make


def ledger_errors(ledger_copy):
    _, errors, _ = loader.load_file(str(ledger_copy / "ledger" / "main.beancount"))
    return errors


def test_valid_buy_check_only_exits_zero_and_leaves_the_journal_untouched(draft, year_path):
    before = year_path.read_bytes()
    path = draft(VALID_BUY)
    assert record.main([str(path), "--check-only"]) == 0
    assert year_path.read_bytes() == before
    assert path.exists()


def test_valid_buy_is_appended_and_the_ledger_loads_clean(draft, year_path, ledger_copy):
    before = year_path.read_text(encoding="utf-8")
    path = draft(VALID_BUY)
    assert record.main([str(path)]) == 0
    after = year_path.read_text(encoding="utf-8")
    assert after.startswith(before.rstrip("\n"))
    assert after.endswith(VALID_BUY)
    assert not path.exists()
    assert ledger_errors(ledger_copy) == []


def test_appended_entry_is_part_of_the_loaded_ledger(draft, ledger_copy):
    record.main([str(draft(VALID_BUY))])
    entries, _, _ = loader.load_file(str(ledger_copy / "ledger" / "main.beancount"))
    narrations = [e.narration for e in entries if isinstance(e, bdata.Transaction)]
    assert narrations.count("Buy GLBX on Alpha") >= 1
    assert any(e.narration == "Buy GLBX on Alpha" and e.date.isoformat() == "2026-11-30"
               for e in entries if isinstance(e, bdata.Transaction))


@pytest.mark.parametrize("text", [UNBALANCED, UNKNOWN_ACCOUNT], ids=["unbalanced", "unknown-account"])
def test_rejected_draft_leaves_the_journal_byte_identical(text, draft, year_path, capsys):
    before = year_path.read_bytes()
    path = draft(text)
    assert record.main([str(path)]) == 1
    assert year_path.read_bytes() == before
    assert path.exists()
    assert "REJECTED" in capsys.readouterr().err


@pytest.mark.parametrize("text", [UNBALANCED, UNKNOWN_ACCOUNT, "not beancount at all ((("], ids=["unbalanced", "unknown", "garbage"])
def test_preview_rejects_with_errors(text, ledger_copy):
    result = record.preview(text)
    assert result.ok is False
    assert result.errors
    assert result.appended_to is None


def test_preview_accepts_a_valid_draft(ledger_copy):
    result = record.preview(VALID_BUY)
    assert result.ok and result.errors == []


def test_record_returns_the_path_it_appended_to(ledger_copy, year_path):
    result = record.record(VALID_BUY)
    assert result.ok
    assert result.appended_to == str(year_path)


def test_missing_ledger_is_a_rejection(tmp_path):
    result = record.preview(VALID_BUY, tmp_path / "absent.beancount")
    assert not result.ok
    assert "not found" in result.errors[0]


def test_missing_year_file_is_a_rejection(ledger_copy, year_path):
    year_path.unlink()
    # The ledger includes the year file, so it no longer loads: validation already rejects.
    assert not record.record(VALID_BUY).ok


def test_usage_errors_exit_two(tmp_path, ledger_copy):
    assert record.main([str(tmp_path / "absent.beancount")]) == 2


def same_day_sell_of_a_lot_the_existing_sell_consumes(entries):
    """A draft that is valid ordered before the year file's same-day sell and invalid after it.

    Entries of one date sort by line number within their source file. As a trailing
    include the draft's lines come first; inside the year file they come last. The draft
    sells one unit from the exact lot that the year file's FIFO sell of the same day
    exhausts, so the lot exists only while the draft is ordered first.
    """
    sell = next(
        e for e in entries
        if isinstance(e, bdata.Transaction) and e.narration == "Sell GLBX on Alpha" and e.date.year == 2026
    )
    first = sell.postings[0]
    cost = first.cost
    return sell.date.isoformat(), (
        f'{sell.date} * "Sell one unit of a lot consumed the same day"\n'
        f"  Assets:Broker:Alpha:GLBX                 -1 GLBX {{{cost.number} {cost.currency}, {cost.date}}} @ 7000.00 ARS\n"
        f"  Equity:Funding:Alpha                     7000.00 ARS\n"
        f"  Income:Capital-Gains\n"
    )


def test_order_sensitive_draft_is_rolled_back(entries, draft, year_path, ledger_copy):
    day, text = same_day_sell_of_a_lot_the_existing_sell_consumes(entries)
    before = year_path.read_bytes()

    assert record.preview(text).ok, "the draft must pass as a trailing include for this case to be meaningful"
    result = record.record(text)

    assert result.ok is False
    assert "rolled back" in result.message
    assert result.errors
    assert year_path.read_bytes() == before
    assert ledger_errors(ledger_copy) == []
    assert day == "2026-02-05"


def test_order_sensitive_draft_is_valid_as_a_trailing_include_with_the_ledger_options(entries, tmp_path, ledger_copy):
    """With the ledger's own options in force, the draft passes as a trailing include.

    This is the premise of the rollback case: only its position inside the year file makes
    the draft invalid.
    """
    _, text = same_day_sell_of_a_lot_the_existing_sell_consumes(entries)
    draft_path = tmp_path / "trailing.beancount"
    draft_path.write_text(text, encoding="utf-8")
    root = tmp_path / "root.beancount"
    ledger_path = (ledger_copy / "ledger" / "main.beancount").as_posix()
    root.write_text(
        "\n".join(['option "booking_method" "FIFO"', f'include "{ledger_path}"', f'include "{draft_path.as_posix()}"', ""]),
        encoding="utf-8",
    )
    _, errors, _ = loader.load_file(str(root))
    assert errors == []


def test_final_position_failure_rolls_the_journal_back(entries, year_path, ledger_copy, monkeypatch):
    """A draft that validates but breaks the ledger once inside the year file is rolled back."""
    _, text = same_day_sell_of_a_lot_the_existing_sell_consumes(entries)
    monkeypatch.setattr(record, "validate", lambda draft_text, ledger_file=None: [])
    before = year_path.read_bytes()

    result = record.record(text)

    assert result.ok is False
    assert "rolled back" in result.message
    assert result.errors
    assert year_path.read_bytes() == before
    assert ledger_errors(ledger_copy) == []


def test_fifo_sell_spanning_several_lots_validates(ledger_copy):
    """A `{}` sell that consumes more than one lot is booked with the ledger's FIFO method."""
    lines = [
        '2026-11-30 * "Sell GLBX on Alpha" ^sell',
        "  Assets:Broker:Alpha:GLBX                 -60 GLBX {} @ 7000.00 ARS",
        "  Equity:Funding:Alpha                     420000.00 ARS",
        "  Income:Capital-Gains",
    ]
    text = chr(10).join(lines) + chr(10)
    result = record.preview(text)
    assert result.ok, result.errors
