"""The engine on the Argentine preset: four lenses, a dollar peg and a parity unit."""

from __future__ import annotations

import pytest

from scripts import lenses, portfolio
from tests import argentina

# Hand-computed from the table in tests/argentina.py at the valuation date.
EXPECTED = {
    "ARS": 1_000_000 + 500 * 1100 + 10 * 5000 + 100 * 0.8 * 1100 + 200_000,
    "ARS_REAL": (1_000_000 + 500 * 1100 + 10 * 5000 + 100 * 0.8 * 1100 + 200_000) * 0.48,
    "USDMEP": 1_000_000 / 1100 + 500 + 50_000 / 1100 + 80 + 200_000 / 1100,
    "USDCCL": 1_000_000 / 1300 + 500 + 50_000 / 1300 + 80 + 200_000 / 1300,
}


@pytest.fixture(scope="module")
def portfolio_ar(tmp_path_factory):
    """(entries, options, plan, buckets, cfg) of the fixture, valued on its second date."""
    env = argentina.build(tmp_path_factory.mktemp("argentina"))
    with pytest.MonkeyPatch.context() as patch:
        for key, value in env.items():
            patch.setenv(key, value)
        yield (*portfolio.load_data(), lenses.load())


@pytest.fixture(autouse=True)
def valuation(monkeypatch):
    monkeypatch.setenv("VALUATION_DATE", argentina.VALUATION)


def test_lens_totals_match_the_hand_computation(portfolio_ar):
    entries, options, _, _, cfg = portfolio_ar
    totals = portfolio.compute_lens_totals(entries, options, cfg.ids)
    for lens, expected in EXPECTED.items():
        assert totals[lens] == pytest.approx(expected, rel=1e-4), lens


@pytest.mark.parametrize("lens", ["ARS", "ARS_REAL", "USDMEP", "USDCCL"])
def test_every_holding_converts_in_every_lens(portfolio_ar, lens):
    entries, options, _, _, _ = portfolio_ar
    values = portfolio.query_account_values(entries, options, lens)
    assert len(values) == 5
    assert all(value and value > 0 for value in values.values())


def test_planning_lens_comes_from_the_configuration(portfolio_ar):
    entries, options, plan, buckets, cfg = portfolio_ar
    assert portfolio.planning_lens(plan, cfg) == "USDMEP"
    allocation = portfolio.compute_allocation(entries, options, plan, buckets, cfg)
    assert allocation["_meta"]["lens"] == "USDMEP"
    assert allocation["_meta"]["net_total"] == pytest.approx(EXPECTED["USDMEP"], rel=1e-4)


@pytest.mark.parametrize("lens", ["ARS_REAL", "USDCCL"])
def test_switching_the_planning_lens_moves_every_view_to_it(portfolio_ar, lens):
    entries, options, plan, buckets, cfg = portfolio_ar
    chosen = {**plan, "planning_lens": lens}
    direct = portfolio.query_account_values(entries, options, lens)
    allocation = portfolio.compute_allocation(entries, options, chosen, buckets, cfg)
    assert allocation["_meta"]["lens"] == lens
    assert allocation["pesos"]["value"] == pytest.approx(float(direct["Assets:Broker:Alpha:Cash:ARS"]))
    drift = portfolio.compute_drift(allocation, chosen, cfg)[0]
    assert drift["actual"] == allocation["pesos"]["value"]
    goals = portfolio.compute_goals(entries, options, chosen, cfg)
    assert goals["lens"] == lens
    assert goals["goals"][1]["current"] == pytest.approx(allocation["pesos"]["value"], abs=0.01)
    holdings = portfolio.compute_holdings(entries, options, chosen, buckets, cfg)
    assert sum(b["value"] for b in holdings["by_broker"].values()) == pytest.approx(EXPECTED[lens], rel=1e-4)


def test_enabled_lenses_lead_with_the_planning_lens(portfolio_ar):
    *_, cfg = portfolio_ar
    assert portfolio.enabled_lenses({}, cfg) == ("USDMEP", "USDCCL", "ARS", "ARS_REAL")
    assert portfolio.enabled_lenses({"lenses": ["ARS"], "planning_lens": "USDCCL"}, cfg) == ("USDCCL", "ARS")
    with pytest.raises(RuntimeError, match="CHF"):
        portfolio.enabled_lenses({"lenses": ["CHF"]}, cfg)


def test_history_and_treemap_are_keyed_by_enabled_lens(portfolio_ar):
    entries, options, plan, _, cfg = portfolio_ar
    history = portfolio.compute_holdings_history(entries, options, plan, cfg)
    assert history["dates"] == ["2026-11-20", "2026-11-27"]
    assert set(history["series"]) == {"STOCK", "BOND", "LEVAR"}
    assert history["series"]["STOCK"]["values"]["ARS"] == [45_000.0, 50_000.0]
    treemap = portfolio.compute_treemap(entries, options, plan, cfg)
    beta = next(node for node in treemap if node["name"] == "Beta")
    assert beta["values"]["ARS"] == 200_000.0
    assert set(beta["values"]) == set(cfg.ids)


def test_a_lens_without_a_price_path_is_an_error_naming_it(portfolio_ar, monkeypatch):
    entries, options, _, _, _ = portfolio_ar
    with pytest.raises(RuntimeError, match="USDMEP"):
        portfolio.compute_lens_totals(entries, options, ("USDMEP",), as_of="2026-11-10")
    with pytest.raises(RuntimeError, match="USDCCL"):
        portfolio.query_account_values(entries, options, "USDCCL", as_of="2026-11-10")
    available = portfolio.available_lens_totals(entries, options, ("ARS", "USDMEP"), as_of="2026-11-10")
    assert "USDMEP" not in available


def test_history_leaves_a_gap_where_a_lens_has_no_price_yet(portfolio_ar):
    entries, options, plan, _, cfg = portfolio_ar
    from beancount.core import data as bdata

    trimmed = [e for e in entries
               if not (isinstance(e, bdata.Price) and str(e.date) == "2026-11-20" and "USDCCL" in (e.currency, e.amount.currency))]
    history = portfolio.compute_holdings_history(trimmed, options, plan, cfg)
    assert history["series"]["STOCK"]["values"]["USDCCL"][0] is None
    assert history["series"]["STOCK"]["values"]["ARS"][0] == 45_000.0
