"""Price-file primitives shared by the price pipeline and the demo generator.

The lens model
--------------
Holdings are valued in four lens commodities: ARS, ARS_REAL, USDMEP and USDCCL. USD is the
currency of dollar cash and dollar-priced instruments; it is not a lens.

beancount converts along at most two hops: directly, or through the position's cost
currency. So every commodity needs, on every price date, a path of length ≤ 2 to each lens:

- ``USDMEP x ARS`` and ``USDCCL y ARS``: the two dollar rates. They are distinct
  commodities; a single USD symbol would collapse them.
- ``USD 1 USDMEP``, ``USD 1 USDCCL``, ``USD x ARS`` (at MEP) and ``USD x*f ARS_REAL``:
  direct edges, because a USD-priced instrument (USD → its price currency → lens) has no
  hop left to go USD → ARS → ARS_REAL.
- ``ARS f ARS_REAL``: the real-lens factor f = CER(base date) / CER(date), so one peso of
  today is worth f pesos of the base date.
- Parity instruments: an opaque unit worth exactly 1 of a currency (for example a managed
  leveraged account tracked as net ARS capital). They carry no cost, so beancount converts
  them only along direct edges; each one gets a direct edge to every lens.

ARS- and USD-priced instruments then reach every lens: instrument → ARS → lens through the
edges above (beancount also uses the inverse of every price).
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import holidays

AR_HOLIDAYS = holidays.AR()

PRICE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})\s+price\s+(\S+)\s+([\d.]+)\s+(\S+)")


def q(value: Decimal, places: str) -> Decimal:
    return value.quantize(Decimal(places))


def price_line(date_str: str, commodity: str, amount: Decimal, currency: str, source: str = "") -> str:
    line = f"{date_str} price {commodity:<12s} {amount} {currency}"
    if source:
        line += f"  ; source:{source}"
    return line


def bridge_prices(
    mep: Decimal,
    ccl: Decimal,
    real_factor: Decimal,
    parity: dict[str, str] | None = None,
) -> list[tuple[str, Decimal, str]]:
    """(commodity, amount, currency) of every FX and bridge edge for one date.

    `parity` maps a parity commodity to the currency its unit is worth one of ("ARS" or
    "USD").
    """
    edges = [
        ("USDMEP", q(mep, "0.01"), "ARS"),
        ("USDCCL", q(ccl, "0.01"), "ARS"),
        ("USD", Decimal("1.00"), "USDMEP"),
        ("USD", Decimal("1.00"), "USDCCL"),
        ("USD", q(mep, "0.01"), "ARS"),
        ("USD", q(mep * real_factor, "0.000001"), "ARS_REAL"),
        ("ARS", q(real_factor, "0.000001"), "ARS_REAL"),
    ]
    for commodity, unit in sorted((parity or {}).items()):
        if unit == "ARS":
            edges += [
                (commodity, Decimal("1.00"), "ARS"),
                (commodity, q(1 / mep, "0.00000001"), "USDMEP"),
                (commodity, q(1 / ccl, "0.00000001"), "USDCCL"),
                (commodity, q(real_factor, "0.000001"), "ARS_REAL"),
            ]
        elif unit == "USD":
            edges += [
                (commodity, Decimal("1.00"), "USDMEP"),
                (commodity, Decimal("1.00"), "USDCCL"),
                (commodity, q(mep, "0.01"), "ARS"),
                (commodity, q(mep * real_factor, "0.000001"), "ARS_REAL"),
            ]
        else:
            raise ValueError(f"parity instrument {commodity}: unit must be ARS or USD, not {unit!r}")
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


def business_days_since(price_date: date, today: date) -> int:
    """Argentine business days after `price_date` up to and including `today`.

    Weekends and national holidays have no market prices, so they never count as days a
    price is late.
    """
    count = 0
    d = price_date + timedelta(days=1)
    while d <= today:
        if d.weekday() < 5 and d not in AR_HOLIDAYS:
            count += 1
        d += timedelta(days=1)
    return count


def is_stale(last_price_date: date, today: date, threshold: int = 2) -> bool:
    return business_days_since(last_price_date, today) > threshold
