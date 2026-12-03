"""Price-file primitives shared by the price pipeline and the demo generator.

The lens model
--------------
Holdings are valued in the lenses declared in lenses.yaml (see scripts/lenses.py).

beancount converts along at most two hops: directly, or through the position's cost
currency. So every money commodity needs, on every price date, a direct price to every
lens: an instrument priced in that currency then reaches each lens in two hops.

Money commodities and where their value comes from:

- the base currency is worth 1;
- a ``rate`` lens is worth the day's quote;
- a pegged currency is worth exactly one unit of each lens it names, and in base what the
  planning lens is worth. A single symbol for two lenses would collapse them;
- the ``real`` lens is only a target: the day's factor index_base / index says how many of
  its units one unit of base is worth;
- a parity instrument is an opaque unit worth exactly 1 of a currency (for example a
  managed leveraged account tracked as net capital). It carries no cost, so beancount
  converts it only along direct edges.

Each unordered pair is written in one direction: beancount derives the inverse.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

import holidays

from scripts.lenses import LensConfig

PRICE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+price\s+(\S+)\s+([\d.]+)\s+(\S+)")


def amount_of(value: Decimal) -> Decimal:
    """`value` with at least two and at most eight decimals."""
    text = format(value.quantize(Decimal("0.00000001")), "f").rstrip("0")
    whole, _, fraction = text.partition(".")
    return Decimal(f"{whole}.{fraction.ljust(2, '0')}")


def price_line(date_str: str, commodity: str, amount: Decimal, currency: str, source: str = "") -> str:
    line = f"{date_str} price {commodity:<12s} {amount} {currency}"
    if source:
        line += f"  ; source:{source}"
    return line


def bridge_prices(
    cfg: LensConfig,
    rates: dict[str, Decimal],
    real_factor: Decimal | None,
    parity: dict[str, str] | None = None,
) -> list[tuple[str, Decimal, str]]:
    """(commodity, amount, currency) of every FX and bridge edge for one date.

    `rates` maps each rate lens to its value in base. `real_factor` is the number of real
    lens units one unit of base is worth, or None without a real lens. `parity` maps a
    parity commodity to the currency its unit is worth one of.
    """
    values = {cfg.base: Decimal(1)}
    values.update({lens.id: rates[lens.id] for lens in cfg.of_kind("rate")})
    for currency, targets in cfg.pegs.items():
        values[currency] = values[cfg.planning if cfg.planning in targets else targets[0]]

    targets = sorted(cfg.lenses, key=lambda lens: lens.kind != "base")
    rate_ids = [lens.id for lens in cfg.of_kind("rate")]
    units = [(c, c) for c in (*rate_ids, *cfg.pegs, cfg.base)]
    for commodity, unit in sorted((parity or {}).items()):
        if unit not in values:
            raise ValueError(f"parity instrument {commodity}: unit {unit!r} is not a priced currency")
        units.append((commodity, unit))

    edges: list[tuple[str, Decimal, str]] = []
    written: set[frozenset[str]] = set()
    for commodity, unit in units:
        for lens in targets:
            pair = frozenset((commodity, lens.id))
            if len(pair) == 1 or pair in written:
                continue
            if lens.kind == "real":
                if real_factor is None:
                    continue
                amount = values[unit] * real_factor
            elif lens.id == unit or lens.id in cfg.pegs.get(unit, ()):
                amount = Decimal(1)
            else:
                amount = values[unit] / values[lens.id]
            written.add(pair)
            edges.append((commodity, amount_of(amount), lens.id))
    return edges


def has_price(date_str: str, commodity: str, currency: str, prices_file: Path) -> bool:
    if not prices_file.exists():
        return False
    pattern = re.compile(
        rf"^{re.escape(date_str)}\s+price\s+{re.escape(commodity)}\s+[\d.]+\s+{re.escape(currency)}(\s|$)",
        re.MULTILINE,
    )
    return bool(pattern.search(prices_file.read_text(encoding="utf-8")))


def emit_price(date_str: str, commodity: str, amount: Decimal, currency: str, prices_file: Path, source: str = "") -> bool:
    """Append a price directive unless one exists for (date, commodity, currency).

    The triple, not the pair, is the key: a commodity has several edges per day in
    different currencies. Returns True when a line was written.
    """
    if has_price(date_str, commodity, currency, prices_file):
        return False
    prices_file.parent.mkdir(parents=True, exist_ok=True)
    with prices_file.open("a", encoding="utf-8", newline="\n") as f:
        f.write(price_line(date_str, commodity, amount, currency, source) + "\n")
    return True


def last_price(commodity: str, prices_dir: Path, currency: str | None = None) -> tuple[str, Decimal, str] | None:
    """(date, amount, currency) of the most recent price of `commodity` in the yearly files."""
    best = None
    for path in sorted(prices_dir.glob("*.beancount")):
        for line in path.read_text(encoding="utf-8").splitlines():
            m = PRICE_RE.match(line.strip())
            if m and m.group(2) == commodity and (currency is None or m.group(4) == currency):
                candidate = (m.group(1), Decimal(m.group(3)), m.group(4))
                if best is None or candidate[0] >= best[0]:
                    best = candidate
    return best


@lru_cache(maxsize=None)
def market_holidays(calendar: str):
    try:
        return holidays.country_holidays(calendar)
    except NotImplementedError as e:
        raise RuntimeError(f"unknown market_calendar {calendar!r}: use a country code") from e


def business_days_since(price_date: date, today: date, calendar: str) -> int:
    """Business days of `calendar` after `price_date` up to and including `today`.

    Weekends and national holidays have no market prices, so they never count as days a
    price is late.
    """
    closed = market_holidays(calendar)
    count = 0
    d = price_date + timedelta(days=1)
    while d <= today:
        if d.weekday() < 5 and d not in closed:
            count += 1
        d += timedelta(days=1)
    return count


def is_stale(last_price_date: date, today: date, calendar: str, threshold: int = 2) -> bool:
    return business_days_since(last_price_date, today, calendar) > threshold
