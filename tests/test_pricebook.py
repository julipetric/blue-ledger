"""Price-file primitives: bridge edges, deduplicated emission, last price and staleness."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from scripts import config, lenses, pricebook

MEP, CCL, FACTOR = Decimal("1000"), Decimal("1250"), Decimal("0.5")

PRESET = lenses.load(config.REPO_ROOT / "presets" / "argentina" / "lenses.yaml")
DOLLARS = lenses.parse({
    "base": "USD", "planning": "USD",
    "lenses": [
        {"id": "USD", "kind": "base"},
        {"id": "EUR", "kind": "rate"},
        {"id": "GBP", "kind": "rate"},
        {"id": "USD_REAL", "kind": "real", "base_date": "2023-01-01", "index_base": 300},
    ],
    "benchmarks": [{"id": "inflation", "kind": "inflation"}],
})


def edges(parity=None):
    return pricebook.bridge_prices(PRESET, {"USDMEP": MEP, "USDCCL": CCL}, FACTOR, parity)


def table(result):
    return {(commodity, currency): amount for commodity, amount, currency in result}


# ─── bridge_prices ───────────────────────────────────────────────────────────


def test_argentine_edges_reach_every_lens():
    found = table(edges({"LEVAR": "ARS", "FEEU": "USD"}))
    expected = {
        ("USDMEP", "ARS"): "1000", ("USDCCL", "ARS"): "1250",
        ("USDMEP", "USDCCL"): "0.8", ("USDMEP", "ARS_REAL"): "500",
        ("USD", "USDMEP"): "1", ("USD", "USDCCL"): "1", ("USD", "ARS"): "1000", ("USD", "ARS_REAL"): "500",
        ("ARS", "ARS_REAL"): "0.5",
        ("LEVAR", "ARS"): "1", ("LEVAR", "USDMEP"): "0.001", ("LEVAR", "USDCCL"): "0.0008",
        ("LEVAR", "ARS_REAL"): "0.5",
        ("FEEU", "USDMEP"): "1", ("FEEU", "USDCCL"): "1", ("FEEU", "ARS"): "1000", ("FEEU", "ARS_REAL"): "500",
    }
    for pair, amount in expected.items():
        assert found[pair] == Decimal(amount), pair


def test_each_pair_is_written_in_one_direction_only():
    pairs = [frozenset((c, to)) for c, _, to in edges({"LEVAR": "ARS"})]
    assert len(pairs) == len(set(pairs))
    assert all(len(pair) == 2 for pair in pairs)


def test_dollar_base_edges():
    found = table(pricebook.bridge_prices(DOLLARS, {"EUR": Decimal("1.10"), "GBP": Decimal("1.25")}, Decimal("0.9")))
    assert found[("EUR", "USD")] == Decimal("1.10")
    assert found[("USD", "USD_REAL")] == Decimal("0.9")
    assert found[("EUR", "USD_REAL")] == Decimal("0.99")
    assert found[("EUR", "GBP")] == Decimal("0.88")
    assert len(found) == 6


def test_amounts_keep_between_two_and_eight_decimals():
    found = table(edges({"LEVAR": "ARS"}))
    assert str(found[("USDMEP", "ARS")]) == "1000.00"
    assert str(found[("LEVAR", "USDMEP")]) == "0.001"
    third = table(pricebook.bridge_prices(DOLLARS, {"EUR": Decimal("1"), "GBP": Decimal("3")}, Decimal("1")))
    assert str(third[("EUR", "GBP")]) == "0.33333333"


def test_without_a_real_factor_there_are_no_real_lens_edges():
    cfg = lenses.parse({"base": "USD", "lenses": [{"id": "USD", "kind": "base"}, {"id": "EUR", "kind": "rate"}],
                        "benchmarks": [{"id": "cash", "kind": "cash"}]})
    assert pricebook.bridge_prices(cfg, {"EUR": Decimal("1.1")}, None) == [("EUR", Decimal("1.10"), "USD")]


def test_parity_instruments_are_emitted_in_name_order():
    names = [e[0] for e in edges({"ZZZ": "ARS", "AAA": "USD"}) if e[0] in {"ZZZ", "AAA"}]
    assert names.index("AAA") < names.index("ZZZ")


def test_parity_with_a_unit_that_is_not_money_is_rejected():
    with pytest.raises(ValueError, match="X: unit"):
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
    assert pricebook.business_days_since(date(2024, 5, 31), date(2024, 5, 31), "US") == 0


def test_weekends_do_not_count():
    # Friday to Monday: only Monday counts.
    assert pricebook.business_days_since(date(2024, 5, 31), date(2024, 6, 3), "US") == 1
    assert pricebook.business_days_since(date(2024, 6, 1), date(2024, 6, 2), "US") == 0


def test_holidays_of_the_market_calendar_do_not_count():
    # 2026-11-26 is Thanksgiving in the US; 2026-11-23 is a holiday in Argentina.
    assert pricebook.business_days_since(date(2026, 11, 25), date(2026, 11, 26), "US") == 0
    assert pricebook.business_days_since(date(2026, 11, 25), date(2026, 11, 26), "AR") == 1
    assert pricebook.business_days_since(date(2026, 11, 20), date(2026, 11, 23), "AR") == 0
    assert pricebook.business_days_since(date(2026, 11, 20), date(2026, 11, 23), "US") == 1


def test_is_stale_uses_the_threshold():
    friday = date(2024, 5, 31)
    assert pricebook.is_stale(friday, date(2024, 6, 4), "US") is False   # 2 business days
    assert pricebook.is_stale(friday, date(2024, 6, 5), "US") is True    # 3 business days
    assert pricebook.is_stale(friday, date(2024, 6, 5), "US", threshold=3) is False
    assert pricebook.is_stale(friday, friday, "US", threshold=0) is False
