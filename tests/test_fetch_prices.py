"""Price adapters and the daily orchestrator, with every HTTP call replaced by a fake."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from scripts import fetch_prices as fp, lenses, pricebook


class FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        return self._payload


@pytest.fixture
def http(monkeypatch):
    """Route httpx.get to a dict {url substring: payload or FakeResponse}; record the calls."""
    routes: dict = {}
    calls: list = []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append((url, params))
        for fragment, payload in routes.items():
            if fragment in url:
                return payload if isinstance(payload, FakeResponse) else FakeResponse(payload)
        raise AssertionError(f"unexpected request: {url}")

    monkeypatch.setattr(fp.httpx, "get", fake_get)
    fake_get.routes, fake_get.calls = routes, calls
    return fake_get


# ─── Adapters ────────────────────────────────────────────────────────────────


def test_dolarapi_is_the_bid_ask_midpoint(http):
    http.routes["dolarapi.com/v1/dolares/bolsa"] = {"compra": 1000, "venta": 1010.5}
    assert fp.src_dolarapi({"casa": "bolsa"}) == (Decimal("1005.25"), "ARS")


def test_http_errors_become_runtime_errors(http):
    http.routes["dolarapi.com"] = FakeResponse({}, status=503)
    with pytest.raises(RuntimeError, match="HTTP 503"):
        fp.src_dolarapi({"casa": "bolsa"})


def test_non_positive_price_is_rejected(http):
    http.routes["dolarapi.com"] = {"compra": 0, "venta": 0}
    with pytest.raises(RuntimeError, match="non-positive"):
        fp.src_dolarapi({"casa": "bolsa"})


def test_argentinadatos_accepts_a_fresh_quote_and_takes_the_latest_of_a_history(http):
    today = date.today()
    http.routes["cotizaciones/dolares/bolsa"] = [
        {"fecha": (today - timedelta(days=3)).isoformat(), "compra": 900, "venta": 902},
        {"fecha": today.isoformat(), "compra": 1000, "venta": 1002},
    ]
    assert fp.src_argentinadatos({"casa": "bolsa"}) == (Decimal("1001.00"), "ARS")


def test_argentinadatos_rejects_a_stale_quote(http):
    old = (date.today() - timedelta(days=fp.ARGENTINADATOS_MAX_AGE_DAYS + 1)).isoformat()
    http.routes["cotizaciones/dolares/bolsa"] = {"fecha": old, "compra": 1000, "venta": 1002}
    with pytest.raises(RuntimeError, match="stale"):
        fp.src_argentinadatos({"casa": "bolsa"})


def test_argentinadatos_rejects_an_undated_quote_and_an_empty_history(http):
    http.routes["cotizaciones/dolares/bolsa"] = {"compra": 1, "venta": 1}
    with pytest.raises(RuntimeError, match="undated"):
        fp.src_argentinadatos({"casa": "bolsa"})
    http.routes["cotizaciones/dolares/bolsa"] = []
    with pytest.raises(RuntimeError, match="empty"):
        fp.src_argentinadatos({"casa": "bolsa"})


def test_data912_finds_the_symbol_and_defaults_to_ars(http):
    http.routes["data912.com/live/arg_bonds"] = [{"symbol": "AAA", "c": 1.5}, {"symbol": "BBB", "c": 70.25}]
    assert fp.src_data912({"panel": "arg_bonds", "symbol": "BBB"}) == (Decimal("70.25"), "ARS")
    assert fp.src_data912({"panel": "arg_bonds", "symbol": "AAA", "currency": "USD"}) == (Decimal("1.5"), "USD")
    with pytest.raises(RuntimeError, match="not in panel"):
        fp.src_data912({"panel": "arg_bonds", "symbol": "ZZZ"})


def test_cafci_divides_the_unit_value_by_one_thousand(http):
    http.routes["fci/mercadoDinero/ultimo"] = [
        {"fondo": "Other - Clase A", "vcp": 1},
        {"fondo": "Fund X - Clase A", "vcp": 2500.5},
    ]
    cfg = {"category": "mercadoDinero", "fund": "Fund X - Clase A"}
    assert fp.src_cafci(cfg) == (Decimal("2.500500"), "ARS")
    assert fp.src_cafci({**cfg, "currency": "USD"})[1] == "USD"
    with pytest.raises(RuntimeError, match="fund not found"):
        fp.src_cafci({**cfg, "fund": "Missing"})


def test_coingecko_returns_the_usd_price(http):
    http.routes["coingecko.com"] = {"coin-x": {"usd": 123.45}}
    assert fp.src_coingecko({"id": "coin-x"}) == (Decimal("123.45"), "USD")
    assert http.calls[-1][1] == {"ids": "coin-x", "vs_currencies": "usd"}


def test_criptoya_averages_bids_and_asks_over_exchanges_with_data(http):
    http.routes["criptoya.com/api/coin/ars/1"] = {
        "buenbit": {"totalBid": 100, "totalAsk": 110},
        "lemoncash": {"totalBid": 102, "totalAsk": 112},
        "ripio": {},
    }
    cfg = {"coin": "coin", "exchanges": ["buenbit", "lemoncash", "ripio"]}
    assert fp.src_criptoya(cfg) == (Decimal("106.00"), "ARS")


def test_criptoya_uses_the_default_exchange_list(http):
    http.routes["criptoya.com"] = {name: {"totalBid": 10, "totalAsk": 12} for name in fp.CRIPTOYA_EXCHANGES}
    assert fp.src_criptoya({"coin": "coin"}) == (Decimal("11.00"), "ARS")


def test_criptoya_without_exchange_data(http):
    http.routes["criptoya.com"] = {"buenbit": {}}
    with pytest.raises(RuntimeError, match="no exchange data"):
        fp.src_criptoya({"coin": "coin"})


def test_bcra_cer_flat_response_shape(http):
    http.routes["bcra.gob.ar"] = {"results": [{"fecha": "2024-05-01", "valor": 10.5}, {"fecha": "2024-05-03", "valor": 11.25}]}
    assert fp.src_bcra_cer({}) == (Decimal("11.25"), "CER")


def test_bcra_cer_grouped_response_shape(http):
    http.routes["bcra.gob.ar"] = {"results": [{"idVariable": 30, "detalle": [
        {"fecha": "2024-05-01", "valor": 10.5}, {"fecha": "2024-05-03", "valor": 11.25}]}]}
    assert fp.src_bcra_cer({}) == (Decimal("11.25"), "CER")


def test_bcra_cer_without_values_or_with_a_bad_status(http):
    http.routes["bcra.gob.ar"] = {"results": []}
    with pytest.raises(RuntimeError, match="no CER"):
        fp.src_bcra_cer({})
    http.routes["bcra.gob.ar"] = FakeResponse({}, status=500)
    with pytest.raises(RuntimeError, match="HTTP 500"):
        fp.src_bcra_cer({})


def test_bcra_cer_honours_a_configured_url(http):
    http.routes["example.test/cer"] = {"results": [{"fecha": "2024-05-03", "valor": 2}]}
    assert fp.src_bcra_cer({"url": "https://example.test/cer"})[0] == Decimal("2")


def test_frankfurter_quotes_one_unit_in_the_target_currency(http):
    http.routes["frankfurter.app/latest"] = {"base": "EUR", "rates": {"USD": 1.0842}}
    assert fp.src_frankfurter({"from": "EUR", "to": "USD"}) == (Decimal("1.0842"), "USD")
    assert http.calls[-1][1] == {"from": "EUR", "to": "USD"}


def test_bls_cpi_takes_the_latest_published_month(http):
    http.routes["api.bls.gov"] = {"status": "REQUEST_SUCCEEDED", "Results": {"series": [{"data": [
        {"year": "2025", "period": "M13", "value": "999"},
        {"year": "2026", "period": "M10", "value": "-"},
        {"year": "2026", "period": "M09", "value": "326.5"},
        {"year": "2026", "period": "M08", "value": "325.9"},
    ]}]}}
    assert fp.src_bls_cpi({}) == (Decimal("326.5"), "CPI")


def test_bls_cpi_without_values(http):
    http.routes["api.bls.gov"] = {"status": "REQUEST_NOT_PROCESSED", "Results": {}}
    with pytest.raises(RuntimeError, match="no CPI"):
        fp.src_bls_cpi({})


# ─── fetch_first ─────────────────────────────────────────────────────────────


def test_fetch_first_falls_through_to_the_next_source(monkeypatch, capsys):
    def boom(cfg):
        raise RuntimeError("down")

    monkeypatch.setitem(fp.SOURCES, "first", boom)
    monkeypatch.setitem(fp.SOURCES, "second", lambda cfg: (Decimal("7"), "ARS"))
    sources = [{"source": "nope"}, {"source": "first"}, {"source": "second"}]
    assert fp.fetch_first("X", sources) == (Decimal("7"), "ARS")
    out = capsys.readouterr().out
    assert "unknown source" in out and "first failed: down" in out


def test_fetch_first_returns_none_when_everything_fails(monkeypatch):
    monkeypatch.setitem(fp.SOURCES, "first", lambda cfg: (_ for _ in ()).throw(RuntimeError("down")))
    assert fp.fetch_first("X", [{"source": "first"}]) is None
    assert fp.fetch_first("X", []) is None


# ─── run_all ─────────────────────────────────────────────────────────────────

CFG = lenses.parse({
    "base": "ARS", "planning": "USDMEP",
    "lenses": [
        {"id": "USDMEP", "kind": "rate", "sources": [{"source": "fake_fx", "casa": "mep"}]},
        {"id": "USDCCL", "kind": "rate", "sources": [{"source": "fake_fx", "casa": "ccl"}]},
        {"id": "ARS", "kind": "base"},
        {"id": "ARS_REAL", "kind": "real", "base_date": "2023-01-02", "index_base": 1.0,
         "sources": [{"source": "fake_cer"}]},
    ],
    "pegs": {"USD": ["USDMEP", "USDCCL"]},
    "benchmarks": [{"id": "inflation", "kind": "inflation"}],
})
PRICING = {
    "instruments": {
        "GLBX": [{"source": "fake_px", "symbol": "GLBX"}],
        "FUSD": [{"source": "fake_px", "symbol": "FUSD", "currency": "USD"}],
    },
    "parity_instruments": {"LEVAR": "ARS"},
}
DAY = "2024-05-03"
BRIDGES = pricebook.bridge_prices(CFG, {"USDMEP": Decimal(1), "USDCCL": Decimal(1)}, Decimal(1), {"LEVAR": "ARS"})


@pytest.fixture
def prices_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("PRICES_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture
def adapters(monkeypatch):
    """All adapters answer; flip `adapters.down` to make every source fail."""
    state = type("State", (), {"down": False})()
    quotes = {"mep": Decimal("1000"), "ccl": Decimal("1250")}

    def check():
        if state.down:
            raise RuntimeError("source down")

    def fx(cfg):
        check()
        return quotes[cfg["casa"]], "ARS"

    def cer(cfg):
        check()
        return Decimal("2"), "CER"

    def px(cfg):
        check()
        return {"GLBX": (Decimal("10.5"), "ARS"), "FUSD": (Decimal("1.25"), "USD")}[cfg["symbol"]]

    monkeypatch.setitem(fp.SOURCES, "fake_fx", fx)
    monkeypatch.setitem(fp.SOURCES, "fake_cer", cer)
    monkeypatch.setitem(fp.SOURCES, "fake_px", px)
    return state


def test_run_all_writes_bridges_then_instruments(prices_dir, adapters):
    assert fp.run_all(DAY, CFG, PRICING) == 0
    lines = (prices_dir / "2024.beancount").read_text(encoding="utf-8").splitlines()
    commodities = [(ln.split()[2], ln.split()[4]) for ln in lines]

    assert commodities[0] == ("USDMEP", "ARS")
    assert commodities[len(BRIDGES):] == [("GLBX", "ARS"), ("FUSD", "USD")]
    joined = "\n".join(lines)
    assert f"{DAY} price USDMEP       1000.00 ARS" in joined
    assert f"{DAY} price USD          1000.00 ARS" in joined
    assert f"{DAY} price ARS          0.50 ARS_REAL" in joined  # index_base / index
    assert f"{DAY} price LEVAR        1.00 ARS" in joined
    assert "price GLBX         10.5 ARS  ; source:fake_px" in joined


def test_run_all_is_idempotent(prices_dir, adapters):
    fp.run_all(DAY, CFG, PRICING)
    first = (prices_dir / "2024.beancount").read_bytes()
    fp.run_all(DAY, CFG, PRICING)
    assert (prices_dir / "2024.beancount").read_bytes() == first


def test_run_all_carries_forward_with_a_stale_count_when_sources_fail(prices_dir, adapters, capsys):
    fp.run_all("2023-12-29", CFG, PRICING)
    adapters.down = True
    stale = fp.run_all(DAY, CFG, PRICING)

    assert stale == 5  # two rates, the index and the two instruments
    new = (prices_dir / "2024.beancount").read_text(encoding="utf-8")
    assert f"{DAY} price USDMEP       1000.00 ARS" in new
    assert f"{DAY} price ARS          0.50 ARS_REAL" in new
    assert f"{DAY} price GLBX         10.5 ARS" in new
    assert f"{DAY} price FUSD         1.25 USD" in new
    assert "STALE: GLBX: carrying forward 10.5 ARS from 2023-12-29" in capsys.readouterr().out


def test_run_all_with_no_source_and_no_history_writes_nothing(prices_dir, adapters, capsys):
    adapters.down = True
    stale = fp.run_all(DAY, CFG, PRICING)
    assert stale == 5
    assert not (prices_dir / "2024.beancount").exists()
    out = capsys.readouterr().out
    assert "bridge edges not written" in out and "no earlier price" in out


def test_run_all_writes_instruments_even_when_the_bridge_is_missing(prices_dir, adapters, monkeypatch):
    def fx_down(cfg):
        raise RuntimeError("down")

    monkeypatch.setitem(fp.SOURCES, "fake_fx", fx_down)
    fp.run_all(DAY, CFG, PRICING)
    text = (prices_dir / "2024.beancount").read_text(encoding="utf-8")
    assert "price GLBX" in text and "USDMEP" not in text


def test_main_prices_only_runs_run_all(prices_dir, adapters, monkeypatch, tmp_path):
    import yaml

    pricing_file = tmp_path / "pricing.yaml"
    pricing_file.write_text(yaml.safe_dump(PRICING), encoding="utf-8")
    lenses_file = tmp_path / "lenses.yaml"
    lenses_file.write_text(yaml.safe_dump({
        "base": "ARS",
        "lenses": [{"id": "ARS", "kind": "base"},
                   {"id": "USDX", "kind": "rate", "sources": [{"source": "fake_fx", "casa": "mep"}]}],
        "benchmarks": [{"id": "cash", "kind": "cash"}],
    }), encoding="utf-8")
    monkeypatch.setenv("PRICING_FILE", str(pricing_file))
    monkeypatch.setenv("LENSES_FILE", str(lenses_file))
    assert fp.main(["--date", DAY, "--prices-only"]) == 0
    assert "price USDX         1000.00 ARS" in (prices_dir / "2024.beancount").read_text(encoding="utf-8")
