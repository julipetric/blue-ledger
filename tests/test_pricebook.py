"""Price-file primitives: bridge edges, deduplicated emission, last price and staleness."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from scripts import pricebook

MEP, CCL, FACTOR = Decimal("1000"), Decimal("1250"), Decimal("0.5")


def edges(parity=None):
    return pricebook.bridge_prices(MEP, CCL, FACTOR, parity)


# ─── bridge_prices ───────────────────────────────────────────────────────────


def test_bridge_edges_without_parity():
    assert edges() == [
        ("USDMEP", Decimal("1000.00"), "ARS"),
        ("USDCCL", Decimal("1250.00"), "ARS"),
        ("USD", Decimal("1.00"), "USDMEP"),
        ("USD", Decimal("1.00"), "USDCCL"),
        ("USD", Decimal("1000.00"), "ARS"),
        ("USD", Decimal("500.000000"), "ARS_REAL"),
        ("ARS", Decimal("0.500000"), "ARS_REAL"),
    ]


def test_ars_parity_instrument_gets_an_edge_to_every_lens():
    extra = [e for e in edges({"LEVAR": "ARS"}) if e[0] == "LEVAR"]
    assert extra == [
        ("LEVAR", Decimal("1.00"), "ARS"),
        ("LEVAR", Decimal("0.00100000"), "USDMEP"),
        ("LEVAR", Decimal("0.00080000"), "USDCCL"),
        ("LEVAR", Decimal("0.500000"), "ARS_REAL"),
    ]


def test_usd_parity_instrument_gets_an_edge_to_every_lens():
    extra = [e for e in edges({"PUSD": "USD"}) if e[0] == "PUSD"]
    assert extra == [
        ("PUSD", Decimal("1.00"), "USDMEP"),
        ("PUSD", Decimal("1.00"), "USDCCL"),
        ("PUSD", Decimal("1000.00"), "ARS"),
        ("PUSD", Decimal("500.000000"), "ARS_REAL"),
    ]


def test_parity_instruments_are_emitted_in_name_order():
    names = [e[0] for e in edges({"ZZZ": "ARS", "AAA": "USD"}) if e[0] in {"ZZZ", "AAA"}]
    assert names.index("AAA") < names.index("ZZZ")


def test_parity_with_an_unknown_unit_is_rejected():
    with pytest.raises(ValueError, match="unit must be ARS or USD"):
        edges({"X": "EUR"})


# ─── emit_price and has_price ────────────────────────────────────────────────


def test_emit_price_writes_once_per_date_commodity_and_currency(tmp_path):
    path = tmp_path / "prices" / "2024.beancount"
    assert pricebook.emit_price("2024-05-03", "GLBX", Decimal("10.5"), "ARS", path, source="x") is True
    assert pricebook.emit_price("2024-05-03", "GLBX", Decimal("99"), "ARS", path) is False
    assert path.read_text(encoding="utf-8").count("price GLBX") == 1
    assert "source:x" in path.read_text(encoding="utf-8")


def test_same_commodity_in_another_currency_or_on_another_date_is_a_new_price(tmp_path):
    path = tmp_path / "2024.beancount"
    assert pricebook.emit_price("2024-05-03", "USD", Decimal("1"), "USDMEP", path)
    assert pricebook.emit_price("2024-05-03", "USD", Decimal("1"), "USDCCL", path)
    assert pricebook.emit_price("2024-05-03", "USD", Decimal("1000"), "ARS", path)
    assert pricebook.emit_price("2024-05-10", "USD", Decimal("1"), "USDMEP", path)
    assert len(path.read_text(encoding="utf-8").splitlines()) == 4


def test_currency_prefix_does_not_collide(tmp_path):
    path = tmp_path / "2024.beancount"
    assert pricebook.emit_price("2024-05-03", "USD", Decimal("1"), "USDMEP", path)
    assert pricebook.emit_price("2024-05-03", "USD", Decimal("1000"), "USD", path)
    assert pricebook.emit_price("2024-05-03", "USDMEP", Decimal("1000"), "ARS", path)
    assert pricebook.emit_price("2024-05-03", "USD", Decimal("1000"), "ARS", path)
    assert not pricebook.has_price("2024-05-03", "USDCCL", "ARS", path)


def test_has_price_on_a_missing_file(tmp_path):
    assert pricebook.has_price("2024-05-03", "GLBX", "ARS", tmp_path / "none.beancount") is False


# ─── last_price ──────────────────────────────────────────────────────────────


@pytest.fixture
def price_dir(tmp_path):
    (tmp_path / "2023.beancount").write_text(
        "; header\n2023-12-29 price GLBX 5.00 ARS\n2023-12-29 price USD 1.00 USDMEP\n", encoding="utf-8"
    )
    (tmp_path / "2024.beancount").write_text(
        "2024-01-05 price GLBX 6.50 ARS  ; source:data912\n2024-01-05 price GLBX 0.01 USD\n", encoding="utf-8"
    )
    return tmp_path


def test_last_price_looks_across_yearly_files(price_dir):
    assert pricebook.last_price("GLBX", price_dir, "ARS") == ("2024-01-05", Decimal("6.50"), "ARS")


def test_last_price_filters_by_currency(price_dir):
    assert pricebook.last_price("GLBX", price_dir, "USD") == ("2024-01-05", Decimal("0.01"), "USD")
    assert pricebook.last_price("USD", price_dir, "USDMEP") == ("2023-12-29", Decimal("1.00"), "USDMEP")


def test_last_price_without_currency_takes_the_latest_line(price_dir):
    assert pricebook.last_price("GLBX", price_dir)[0] == "2024-01-05"


def test_last_price_unknown_commodity(price_dir, tmp_path):
    assert pricebook.last_price("NOPE", price_dir) is None
    assert pricebook.last_price("GLBX", tmp_path / "empty") is None


def test_price_line_format():
    assert pricebook.price_line("2024-01-05", "GLBX", Decimal("6.5"), "ARS") == "2024-01-05 price GLBX         6.5 ARS"
    assert pricebook.price_line("2024-01-05", "GLBX", Decimal("6.5"), "ARS", "data912").endswith("; source:data912")
    parsed = pricebook.PRICE_RE.match(pricebook.price_line("2024-01-05", "GLBX", Decimal("6.5"), "ARS"))
    assert parsed.groups() == ("2024-01-05", "GLBX", "6.5", "ARS")


# ─── Business days and staleness ─────────────────────────────────────────────


def test_same_day_is_zero_business_days():
    assert pricebook.business_days_since(date(2024, 5, 31), date(2024, 5, 31)) == 0


def test_weekends_do_not_count():
    # Friday to Monday: only Monday counts.
    assert pricebook.business_days_since(date(2024, 5, 31), date(2024, 6, 3)) == 1
    assert pricebook.business_days_since(date(2024, 6, 1), date(2024, 6, 2)) == 0


def test_argentine_holidays_do_not_count():
    # 2024-05-01 (Wednesday) is Labour Day.
    assert pricebook.business_days_since(date(2024, 4, 30), date(2024, 5, 1)) == 0
    assert pricebook.business_days_since(date(2024, 4, 30), date(2024, 5, 2)) == 1
    assert date(2024, 5, 1) in pricebook.AR_HOLIDAYS


def test_is_stale_uses_the_threshold():
    friday = date(2024, 5, 31)
    assert pricebook.is_stale(friday, date(2024, 6, 4)) is False   # 2 business days
    assert pricebook.is_stale(friday, date(2024, 6, 5)) is True    # 3 business days
    assert pricebook.is_stale(friday, date(2024, 6, 5), threshold=3) is False
    assert pricebook.is_stale(friday, friday, threshold=0) is False
