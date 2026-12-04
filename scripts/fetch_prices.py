#!/usr/bin/env python3
"""Daily price pipeline: fetch end-of-day prices and append them to the price file.

Exchange rates and the price index come from the sources of each lens in LENSES_FILE
(see scripts/lenses.py). Instruments are priced from PRICING_FILE:

    instruments:              # commodity -> sources, tried in order
      GLBX: [{source: data912, panel: arg_cedears, symbol: GLBX}]
      HDB30: [{source: data912, panel: arg_bonds, symbol: HDB30D, currency: USD}]
      MMARS: [{source: cafci, category: mercadoDinero, fund: "Fund name - Clase A"}]
      COIN: [{source: coingecko, id: coin-id}, {source: criptoya, coin: coin}]
    parity_instruments:       # commodity -> unit currency (see scripts/pricebook.py)
      LEVAR: ARS

Order of work: the exchange rates and the real-lens factor first, then the bridge edges for
the date, then instruments. When every source of a commodity fails, its last known price
is carried forward under today's date with a STALE warning.

After prices, the pipeline writes today's snapshot, rebuilds the ledger rows of the
contributions CSV and refreshes past snapshots. Each of those steps is non-fatal: the
price file is the primary output and the others are derived from it. Committing the
results is the caller's job (the scheduled workflow).

Every source is a public market-data API; none needs credentials.

Usage:
    uv run python scripts/fetch_prices.py [--date YYYY-MM-DD] [--prices-only]
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import date, timedelta
from decimal import Decimal
from typing import Callable, Optional

import httpx
import yaml

from scripts import config, lenses, pricebook
from scripts.lenses import LensConfig

USER_AGENT = "blue-ledger/0.1"
TIMEOUT = 15
ARGENTINADATOS_MAX_AGE_DAYS = 5
CRIPTOYA_EXCHANGES = ["buenbit", "ripio", "letsbit"]

Quote = Optional[tuple[Decimal, str]]


def warn(msg: str) -> None:
    print(f"[WARN] {msg}")


def _get(url: str, **params):
    resp = httpx.get(url, params=params or None, headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code} from {url}")
    return resp.json()


def _positive(value, places: str | None = None) -> Decimal:
    number = Decimal(str(value))
    if places:
        number = number.quantize(Decimal(places))
    if number <= 0:
        raise RuntimeError(f"non-positive price {number}")
    return number


# ─── Source adapters ──────────────────────────────────────────────────────────
# Each adapter takes the source's config dict and returns (price, currency) or raises.


def src_dolarapi(cfg: dict) -> tuple[Decimal, str]:
    data = _get(f"https://dolarapi.com/v1/dolares/{cfg['casa']}")
    return _positive((data["compra"] + data["venta"]) / 2, "0.01"), "ARS"


def src_argentinadatos(cfg: dict) -> tuple[Decimal, str]:
    """Dollar rate from the full daily history; quotes older than a few days are refused."""
    data = _get(f"https://api.argentinadatos.com/v1/cotizaciones/dolares/{cfg['casa']}")
    if isinstance(data, list):
        if not data:
            raise RuntimeError("empty history")
        data = max(data, key=lambda row: row.get("fecha", ""))
    fecha = data.get("fecha")
    if fecha is None or date.today() - date.fromisoformat(fecha) > timedelta(days=ARGENTINADATOS_MAX_AGE_DAYS):
        raise RuntimeError(f"stale or undated quote ({fecha})")
    return _positive((data["compra"] + data["venta"]) / 2, "0.01"), "ARS"


def src_data912(cfg: dict) -> tuple[Decimal, str]:
    """Last price from a data912 live panel (arg_cedears, arg_bonds, arg_stocks, ...)."""
    items = _get(f"https://data912.com/live/{cfg['panel']}")
    for item in items:
        if item.get("symbol") == cfg["symbol"]:
            return _positive(item["c"]), cfg.get("currency", "ARS")
    raise RuntimeError(f"symbol {cfg['symbol']} not in panel {cfg['panel']}")


def src_coingecko(cfg: dict) -> tuple[Decimal, str]:
    data = _get("https://api.coingecko.com/api/v3/simple/price", ids=cfg["id"], vs_currencies="usd")
    return _positive(data[cfg["id"]]["usd"]), "USD"


def src_criptoya(cfg: dict) -> tuple[Decimal, str]:
    """ARS price averaged over several exchanges' bid and ask."""
    data = _get(f"https://criptoya.com/api/{cfg['coin']}/ars/1")
    bids, asks = [], []
    for exchange in cfg.get("exchanges", CRIPTOYA_EXCHANGES):
        quote = data.get(exchange, {})
        if quote.get("totalBid") and quote.get("totalAsk"):
            bids.append(quote["totalBid"])
            asks.append(quote["totalAsk"])
    if not bids:
        raise RuntimeError("no exchange data")
    return _positive((sum(bids) / len(bids) + sum(asks) / len(asks)) / 2, "0.01"), "ARS"


def src_cafci(cfg: dict) -> tuple[Decimal, str]:
    """Fund NAV per unit from the CAFCI feed on ArgentinaDatos.

    CAFCI publishes the unit value (vcp) per 1000 units, for peso and dollar funds alike,
    so the price of one unit is vcp / 1000 in the fund's currency. Fund names must match
    the feed exactly, accents included.
    """
    items = _get(f"https://api.argentinadatos.com/v1/finanzas/fci/{cfg['category']}/ultimo")
    for item in items:
        if item.get("fondo") == cfg["fund"]:
            return _positive(Decimal(str(item["vcp"])) / 1000, "0.000001"), cfg.get("currency", "ARS")
    raise RuntimeError(f"fund not found: {cfg['fund']!r}")


def src_bcra_cer(cfg: dict) -> tuple[Decimal, str]:
    """Latest CER index value from the BCRA statistics API (variable 30)."""
    url = cfg.get("url", "https://api.bcra.gob.ar/estadisticas/v4.0/monetarias/30")
    since = (date.today() - timedelta(days=10)).isoformat()
    resp = httpx.get(url, params={"desde": since, "hasta": date.today().isoformat()},
                     headers={"User-Agent": USER_AGENT}, timeout=TIMEOUT)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code} from {url}")
    results = resp.json().get("results", [])
    points = []
    for row in results:
        if "detalle" in row:  # grouped response shape
            points += row["detalle"]
        else:
            points.append(row)
    if not points:
        raise RuntimeError("no CER values")
    latest = max(points, key=lambda p: p["fecha"])
    return _positive(latest["valor"]), "CER"


def src_frankfurter(cfg: dict) -> tuple[Decimal, str]:
    """European Central Bank reference rate: one unit of `from`, in `to`."""
    data = _get("https://api.frankfurter.app/latest", **{"from": cfg["from"], "to": cfg["to"]})
    return _positive(data["rates"][cfg["to"]]), cfg["to"]


def src_bls_cpi(cfg: dict) -> tuple[Decimal, str]:
    """Latest published month of the US consumer price index (BLS series CUUR0000SA0).

    The index is monthly; between publications the latest value stands.
    """
    series = cfg.get("series", "CUUR0000SA0")
    data = _get(f"https://api.bls.gov/publicAPI/v2/timeseries/data/{series}")
    months = [
        row
        for found in data.get("Results", {}).get("series", [])
        for row in found.get("data", [])
        # M13 is the annual average, and "-" marks a month with no value.
        if re.fullmatch(r"M(0[1-9]|1[0-2])", row.get("period", "")) and row.get("value", "-") != "-"
    ]
    if not months:
        raise RuntimeError("no CPI values")
    latest = max(months, key=lambda row: (row["year"], row["period"]))
    return _positive(latest["value"]), "CPI"


SOURCES: dict[str, Callable[[dict], tuple[Decimal, str]]] = {
    "dolarapi": src_dolarapi,
    "argentinadatos": src_argentinadatos,
    "data912": src_data912,
    "coingecko": src_coingecko,
    "criptoya": src_criptoya,
    "cafci": src_cafci,
    "bcra_cer": src_bcra_cer,
    "frankfurter": src_frankfurter,
    "bls_cpi": src_bls_cpi,
}


def hist_argentinadatos(cfg: dict, since: str) -> list[tuple[str, float]]:
    """(date, sell rate) of every day from `since`, of one Argentine dollar rate."""
    data = _get(f"https://api.argentinadatos.com/v1/cotizaciones/dolares/{cfg['casa']}")
    return sorted((row["fecha"], float(row["venta"])) for row in data if row.get("fecha", "") >= since and row.get("venta"))


HISTORY_SOURCES: dict[str, Callable[[dict, str], list[tuple[str, float]]]] = {
    "argentinadatos": hist_argentinadatos,
}


def fetch_history(cfg: dict, since: str) -> list[tuple[str, float]]:
    """The rate history a benchmark's `history` source publishes from `since`."""
    adapter = HISTORY_SOURCES.get(cfg.get("source"))
    if adapter is None:
        raise RuntimeError(f"unknown history source {cfg.get('source')!r}")
    return adapter(cfg, since)


def fetch_first(name: str, sources: list[dict]) -> Quote:
    for cfg in sources:
        adapter = SOURCES.get(cfg.get("source"))
        if adapter is None:
            warn(f"{name}: unknown source {cfg.get('source')!r}")
            continue
        try:
            return adapter(cfg)
        except Exception as e:  # any failure moves on to the next source
            warn(f"{name}: {cfg['source']} failed: {e}")
    return None


# ─── Orchestrator ─────────────────────────────────────────────────────────────


def load_pricing() -> dict:
    with open(config.pricing_file(), encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def run_all(date_str: str, cfg: LensConfig, pricing: dict) -> int:
    """Fetch and write every configured price for `date_str`. Returns the stale count."""
    prices_dir = config.prices_dir()
    out = config.prices_file(date.fromisoformat(date_str).year)
    stale = 0

    def resolve(name: str, sources: list[dict], currency: str | None = None) -> Quote:
        """First answer of `sources`, else the last known price; `currency` pins the quote's."""
        nonlocal stale
        quote = fetch_first(name, sources)
        if quote is not None and currency not in (None, quote[1]):
            warn(f"{name}: quoted in {quote[1]}, expected {currency}")
            quote = None
        if quote is not None:
            return quote
        stale += 1
        last = pricebook.last_price(name, prices_dir, currency)
        if last is None:
            warn(f"{name}: no source answered and no earlier price; skipped")
            return None
        warn(f"STALE: {name}: carrying forward {last[1]} {last[2]} from {last[0]}")
        return last[1], last[2]

    rates = {lens.id: resolve(lens.id, list(lens.sources), cfg.base) for lens in cfg.of_kind("rate")}

    real_factor = None
    real = next(iter(cfg.of_kind("real")), None)
    if real is not None:
        index = fetch_first(real.id, list(real.sources))
        if index is not None:
            real_factor = Decimal(str(real.index_base)) / index[0]
        else:
            stale += 1
            last = pricebook.last_price(cfg.base, prices_dir, real.id)
            real_factor = last[1] if last else None
            warn(f"STALE: {real.id} factor carried forward ({real_factor})")

    if any(quote is None for quote in rates.values()) or (real is not None and real_factor is None):
        warn("bridge edges not written: an exchange rate or the real-lens factor is missing")
    else:
        parity = pricing.get("parity_instruments", {}) or {}
        values = {lens_id: quote[0] for lens_id, quote in rates.items()}
        for commodity, amount, currency in pricebook.bridge_prices(cfg, values, real_factor, parity):
            pricebook.emit_price(date_str, commodity, amount, currency, out)

    for commodity, sources in (pricing.get("instruments", {}) or {}).items():
        quote = resolve(commodity, sources)
        if quote is not None:
            pricebook.emit_price(date_str, commodity, quote[0], quote[1], out, source=sources[0].get("source", ""))
    return stale


def main(argv: list[str] | None = None) -> int:
    from scripts import snapshot, sync_contributions

    parser = argparse.ArgumentParser(description="Fetch today's prices and update derived files.")
    parser.add_argument("--date", help="price date (default: today in the lenses' timezone)")
    parser.add_argument("--prices-only", action="store_true", help="skip snapshot and contribution steps")
    args = parser.parse_args(argv)

    cfg = lenses.load()
    date_str = args.date or snapshot.market_today(cfg)
    print(f"[INFO] fetching prices for {date_str}")
    stale = run_all(date_str, cfg, load_pricing())

    if not args.prices_only:
        steps = [
            ("snapshot", lambda: snapshot.write_snapshot(date_str)),
            ("contributions", lambda: sync_contributions.sync_contributions()),
            ("snapshot refresh", lambda: snapshot.refresh_snapshots()),
        ]
        for name, step in steps:
            try:
                step()
            except Exception as e:
                warn(f"{name} step failed; prices are still written: {e}")

    if stale:
        print(f"[WARN] {stale} price(s) carried forward or missing")
    return 0


if __name__ == "__main__":
    sys.exit(main())
