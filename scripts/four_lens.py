#!/usr/bin/env python3
"""Four-lens valuation report and internal-consistency check.

Values every asset account in the four lenses (ARS nominal, inflation-adjusted ARS_REAL,
USD MEP, USD CCL), prints a table with totals, and asserts:

1. Every lens total is positive.
2. No holding is dropped from a lens. beancount leaves a commodity with no price path to
   the target currency unconverted, and a total over that lens silently omits it; so
   every account with a balance must convert in all four lenses.
3. The USDMEP and USDCCL totals differ: equal totals mean one rate is leaking into the
   other lens.
4. ARS_REAL is below ARS nominal: with positive inflation since the CER base date, the
   real lens must shrink the peso value.

Exits 0 when every assertion passes, 1 otherwise.

Usage:
    uv run python scripts/four_lens.py
"""

from __future__ import annotations

import sys
from decimal import Decimal

from beanquery import query

from scripts import config
from scripts.portfolio import LENSES, inv_value, load_ledger


def query_lens(entries, options, lens: str, as_of: str) -> dict:
    """{account: converted value or None} for one lens.

    The value is None when the account holds nothing, and also when it holds a commodity
    with no price path to `lens` (the conversion leaves it in its own currency).
    """
    sql = (
        f"SELECT account, CONVERT(SUM(position), '{lens}', {as_of}) AS val "
        f"WHERE account ~ '^Assets' GROUP BY account ORDER BY account"
    )
    _, rows = query.run_query(entries, options, sql)
    result = {}
    for account, inv in rows:
        positions = [p for p in inv if p.units.number != 0]
        if not positions:
            result[account] = None
        elif any(p.units.currency != lens for p in positions):
            result[account] = "UNCONVERTED"
        else:
            result[account] = inv_value(inv)
    return result


def fmt(val) -> str:
    if val is None:
        return "-"
    if val == "UNCONVERTED":
        return "NO PATH"
    return f"{val:>18,.2f}"


def main() -> int:
    as_of = config.valuation_date()
    ledger = config.ledger_file()
    print(f"Loading: {ledger} (valuation date {as_of})")
    try:
        entries, options = load_ledger(ledger)
    except RuntimeError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"  {len(entries)} directives loaded, 0 errors.\n")

    lens_data = {lens: query_lens(entries, options, lens, as_of) for lens in LENSES}
    accounts = sorted({a for data in lens_data.values() for a in data})

    col_w, hdr_w = 45, 20
    print(f"{'ACCOUNT':<{col_w}}" + "".join(f"{lens:>{hdr_w}}" for lens in LENSES))
    print("-" * (col_w + hdr_w * len(LENSES)))
    totals = {lens: Decimal(0) for lens in LENSES}
    for account in accounts:
        cells = []
        for lens in LENSES:
            val = lens_data[lens].get(account)
            cells.append(f"{fmt(val):>{hdr_w}}")
            if isinstance(val, Decimal):
                totals[lens] += val
        print(f"{account:<{col_w}}" + "".join(cells))
    print("-" * (col_w + hdr_w * len(LENSES)))
    print(f"{'TOTALS':<{col_w}}" + "".join(f"{fmt(totals[lens]):>{hdr_w}}" for lens in LENSES))
    print()

    print("--- Assertions ---")
    failures = []

    for lens in LENSES:
        ok = totals[lens] > 0
        print(f"  [1] {lens} total > 0: {'PASS' if ok else 'FAIL'}")
        if not ok:
            failures.append(f"{lens} total is not positive ({totals[lens]})")

    held = [a for a in accounts if any(lens_data[lens].get(a) is not None for lens in LENSES)]
    dropped = [
        (a, lens) for a in held for lens in LENSES if not isinstance(lens_data[lens].get(a), Decimal)
    ]
    print(f"  [2] {len(held)} held accounts convert in all four lenses: {'PASS' if not dropped else 'FAIL'}")
    for account, lens in dropped:
        failures.append(f"{account} has no value in {lens} (missing price path)")

    ok = totals["USDMEP"] != totals["USDCCL"]
    print(f"  [3] USDMEP total != USDCCL total: {'PASS' if ok else 'FAIL'}")
    if not ok:
        failures.append("USDMEP and USDCCL totals are equal (rate leak between lenses)")

    ok = totals["ARS_REAL"] < totals["ARS"]
    print(f"  [4] ARS_REAL < ARS nominal: {'PASS' if ok else 'FAIL'}")
    if not ok:
        failures.append("ARS_REAL total is not below ARS nominal (real lens not applied)")
    print()

    if failures:
        print(f"FAILED - {len(failures)} assertion(s):")
        for f in failures:
            print(f"  x {f}")
        return 1
    print("ALL ASSERTIONS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
