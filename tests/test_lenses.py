"""The lens configuration: what lenses.yaml may declare and what is rejected."""

from __future__ import annotations

import copy

import pytest

from scripts import config, lenses

PRESET = config.REPO_ROOT / "presets" / "argentina" / "lenses.yaml"

VALID = {
    "base": "USD",
    "planning": "USD",
    "timezone": "America/New_York",
    "market_calendar": "US",
    "lenses": [
        {"id": "USD", "label": "US dollars", "symbol": "$", "kind": "base"},
        {"id": "EUR", "label": "Euros", "symbol": "€", "kind": "rate",
         "sources": [{"source": "frankfurter", "from": "EUR", "to": "USD"}]},
        {"id": "USD_REAL", "label": "Dollars of Jan 2023", "symbol": "$", "kind": "real",
         "base_date": "2023-01-01", "index_base": 300.0, "sources": [{"source": "bls_cpi"}]},
    ],
    "benchmarks": [{"id": "inflation", "kind": "inflation", "label": "US inflation"}],
}


def with_change(change) -> dict:
    data = copy.deepcopy(VALID)
    change(data)
    return data


def test_parse_reads_lenses_in_declared_order():
    cfg = lenses.parse(VALID)
    assert cfg.ids == ("USD", "EUR", "USD_REAL")
    assert cfg.lens("EUR").symbol == "€"
    assert [l.id for l in cfg.of_kind("rate")] == ["EUR"]
    assert cfg.lens("USD_REAL").index_base == 300.0
    assert cfg.money_commodities == frozenset({"USD", "EUR", "USD_REAL"})


def test_argentina_preset_declares_the_four_lenses_and_the_dollar_peg():
    cfg = lenses.load(PRESET)
    assert (cfg.base, cfg.planning, cfg.market_calendar) == ("ARS", "USDMEP", "AR")
    assert set(cfg.ids) == {"ARS", "ARS_REAL", "USDMEP", "USDCCL"}
    assert cfg.pegs == {"USD": ("USDMEP", "USDCCL")}
    assert cfg.money_commodities == frozenset({"ARS", "ARS_REAL", "USDMEP", "USDCCL", "USD", "USDBLUE"})
    blue = next(b for b in cfg.benchmarks if b.id == "blue")
    assert (blue.kind, blue.currency, blue.column) == ("cash", "USD", "blue_sell")
    assert blue.history == {"source": "argentinadatos", "casa": "blue"}


def test_unknown_lens_is_an_error_naming_it():
    with pytest.raises(RuntimeError, match="CHF"):
        lenses.parse(VALID).lens("CHF")


@pytest.mark.parametrize("change, message", [
    (lambda d: d.update(base="EUR"), "base"),
    (lambda d: d["lenses"].append({"id": "JPY", "label": "Yen", "symbol": "¥", "kind": "base"}), "base"),
    (lambda d: d.update(planning="CHF"), "planning"),
    (lambda d: d["lenses"].append(dict(d["lenses"][2], id="OTHER_REAL")), "real"),
    (lambda d: d["lenses"][2].pop("base_date"), "base_date"),
    (lambda d: d["lenses"][2].pop("index_base"), "index_base"),
    (lambda d: d["lenses"][1].update(id="eur'; --"), "id"),
    (lambda d: d["lenses"].append(dict(d["lenses"][1])), "twice"),
    (lambda d: d["lenses"][1].update(kind="magic"), "kind"),
    (lambda d: d.update(pegs={"USDC": ["CHF"]}), "peg"),
    (lambda d: d.update(benchmarks=[{"id": "x", "kind": "magic", "label": "X"}]), "kind"),
    (lambda d: d.update(benchmarks=[]), "benchmark"),
    (lambda d: d.pop("lenses"), "lenses"),
])
def test_invalid_configurations_are_rejected(change, message):
    with pytest.raises(RuntimeError, match=message):
        lenses.parse(with_change(change))


def test_load_reports_a_missing_file(tmp_path):
    with pytest.raises(RuntimeError, match="missing"):
        lenses.load(tmp_path / "lenses.yaml")


def test_load_follows_lenses_file(monkeypatch):
    monkeypatch.setenv("LENSES_FILE", str(PRESET))
    assert lenses.load().base == "ARS"


def test_settings_are_read_only_unless_enabled(monkeypatch):
    monkeypatch.delenv("CONFIG_WRITABLE", raising=False)
    assert config.config_writable() is False
    monkeypatch.setenv("CONFIG_WRITABLE", "1")
    assert config.config_writable() is True
