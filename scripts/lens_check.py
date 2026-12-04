#!/usr/bin/env python3
"""Valuation report in every declared lens, with internal-consistency assertions.

Values every asset account in each lens, prints a table with totals, and asserts:

1. Every lens total is positive.
2. No holding is dropped from a lens. beancount leaves a commodity with no price path to
   the target currency unconverted, and a total over that lens silently omits it; so
   every account with a balance must convert in every lens.
3. Rate lenses give totals different from the base total and from one another: equal
   totals mean one rate is leaking into another lens.
4. The real lens total is below the base total: with positive inflation since its base
   date, deflating must shrink the figure.

Exits 0 when every assertion passes, 1 otherwise.

Usage:
    uv run python scripts/lens_check.py
"""

from __future__ import annotations

import sys
from decimal import Decimal

from scripts import bql, config, lenses
from scripts.portfolio import converted, load_ledger

NO_PATH = "NO PATH"


def query_lens(entries, options, lens: str, as_of: str) -> dict:
    """{account: converted value, None when it holds nothing, or NO_PATH} for one lens."""
    sql = (
        f"SELECT account, CONVERT(SUM(position), '{lens}', {as_of}) AS val "
        f"WHERE account ~ '^Assets' GROUP BY account ORDER BY account"
    )
    _, rows = bql.run_query(entries, options, sql)
    result = {}
    for account, inv in rows:
        try:
            result[account] = converted(inv, lens, account)
        except RuntimeError:
            result[account] = NO_PATH
    return result


def fmt(val) -> str:
    if val is None:
        return "-"
    if val == NO_PATH:
        return NO_PATH
    return f"{val:,.2f}"


def main() -> int:
    as_of = config.valuation_date()
    ledger = config.ledger_file()
    print(f"Loading: {ledger} (valuation date {as_of})")
    try:
        cfg = lenses.load()
        entries, options = load_ledger(ledger)
    except RuntimeError as e:
        print(f"ERROR: {e}")
        return 1
    print(f"  {len(entries)} directives loaded, 0 errors.\n")

    data = {lens: query_lens(entries, options, lens, as_of) for lens in cfg.ids}
    accounts = sorted({a for values in data.values() for a in values})

    col_w, hdr_w = 45, 20
    print(f"{'ACCOUNT':<{col_w}}" + "".join(f"{lens:>{hdr_w}}" for lens in cfg.ids))
    print("-" * (col_w + hdr_w * len(cfg.ids)))
    totals = {lens: Decimal(0) for lens in cfg.ids}
    for account in accounts:
        for lens in cfg.ids:
            val = data[lens].get(account)
            if isinstance(val, Decimal):
                totals[lens] += val
        print(f"{account:<{col_w}}" + "".join(f"{fmt(data[lens].get(account)):>{hdr_w}}" for lens in cfg.ids))
    print("-" * (col_w + hdr_w * len(cfg.ids)))
    print(f"{'TOTALS':<{col_w}}" + "".join(f"{fmt(totals[lens]):>{hdr_w}}" for lens in cfg.ids))
    print()

    print("--- Assertions ---")
    failures = []

    def verdict(number: int, text: str, problems: list[str]) -> None:
        print(f"  [{number}] {text}: {'FAIL' if problems else 'PASS'}")
        failures.extend(problems)

    verdict(1, "every lens total is positive",
            [f"{lens} total is not positive ({totals[lens]})" for lens in cfg.ids if totals[lens] <= 0])

    held = [a for a in accounts if any(data[lens].get(a) is not None for lens in cfg.ids)]
    verdict(2, f"{len(held)} held accounts convert in all {len(cfg.ids)} lenses",
            [f"{a} has no value in {lens} (missing price path)"
             for a in held for lens in cfg.ids if not isinstance(data[lens].get(a), Decimal)])

    quoted = [cfg.base, *[lens.id for lens in cfg.of_kind("rate")]]
    verdict(3, "rate lens totals differ from base and from each other",
            [f"{a} and {b} totals are equal (rate leak between lenses)"
             for i, a in enumerate(quoted) for b in quoted[i + 1:] if totals[a] == totals[b]])

    verdict(4, "the real lens is below base",
            [f"{lens.id} total is not below {cfg.base} (real lens not applied)"
             for lens in cfg.of_kind("real") if totals[lens.id] >= totals[cfg.base]])
    print()

    if failures:
        print(f"FAILED - {len(failures)} assertion(s):")
        for failure in failures:
            print(f"  x {failure}")
        return 1
    print("ALL ASSERTIONS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
