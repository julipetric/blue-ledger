#!/usr/bin/env python3
"""Ledger health gate: one command that confirms the books load and key invariants hold.

Rows (all must pass):

1. LOAD           The ledger loads with zero errors (opens precede use, balances hold,
                  tolerances are met). Later rows are meaningless without it, so a failure
                  here stops the check.
2. COST BASIS     Total cost in USDMEP is within ±band_pct of the expected figure.
3. TOTAL VALUE    Total market value in USDMEP is within ±band_pct of the expected figure.
                  Expected = the baseline measured on baseline.date plus the net
                  contributions recorded since, at the valuation date's MEP: a contribution
                  moves cost and value by its own amount, so only market moves and modeling
                  errors count against the band. A larger move means a structural change;
                  measure new baselines then (all five values on the same day).
4. PLUG           Equity:Reconciliation, the visible reconciliation plug, stays below
                  plug_max_usd. A larger plug is a modeling error, not rounding.
5. INVENTORY      Every required account exists, and no forbidden commodity appears.
6. TRAJECTORY     Contributions span at least min_contribution_years calendar years.
7. P/L            Every asset account with a balance reports both cost and market value.
8. FRESHNESS      The latest USDMEP price is at most max_price_age_business_days Argentine
                  business days older than the valuation date.

Thresholds and baselines come from CHECK_FILE. The valuation date is VALUATION_DATE
(default today).

Usage:
    uv run python scripts/check.py        (scripts/check.sh is a wrapper)
Exit: 0 all rows pass, 1 otherwise.
"""

from __future__ import annotations

import sys
from datetime import date

import yaml
from beancount import loader
from beancount.core import data as bdata
from beancount.core import prices as bprices
from beanquery import query

from scripts import config, pricebook
from scripts.portfolio import inv_value


class Report:
    def __init__(self) -> None:
        self.failures = 0

    def ok(self, msg: str) -> None:
        print(f"[PASS] {msg}")

    def fail(self, msg: str) -> None:
        print(f"[FAIL] {msg}")
        self.failures += 1

    def check(self, cond: bool, ok_msg: str, fail_msg: str) -> None:
        self.ok(ok_msg) if cond else self.fail(fail_msg)


def scalar(entries, options, sql: str) -> float | None:
    _, rows = query.run_query(entries, options, sql)
    if not rows:
        return None
    value = inv_value(rows[0][0])
    return float(value) if value is not None else None


def net_contributions(entries) -> dict[str, float]:
    """Net contributions by currency, positive for money in."""
    totals: dict[str, float] = {}
    for entry in entries:
        if isinstance(entry, bdata.Transaction):
            for p in entry.postings:
                if p.account == "Income:Contributions":
                    totals[p.units.currency] = totals.get(p.units.currency, 0.0) - float(p.units.number)
    return totals


def main() -> int:
    cfg = yaml.safe_load(config.check_file().read_text(encoding="utf-8")) or {}
    ledger = config.ledger_file()
    as_of = config.valuation_date()
    band = float(cfg.get("band_pct", 15))
    r = Report()

    print(f"check - ledger {ledger}, valuation date {as_of}\n")

    entries, errors, options = loader.load_file(str(ledger))
    if errors:
        r.fail(f"LOAD - {len(errors)} loader error(s)")
        for e in errors[:20]:
            print(f"    {e}")
        print("\nRESULT: FAIL (ledger does not load)")
        return 1
    r.ok(f"LOAD - {len(entries)} directives, 0 errors")

    # Rows 2-3: cost and value against baseline + contributions since.
    base = cfg.get("baseline", {})
    price_map = bprices.build_price_map(entries)
    _, mep = bprices.get_price(price_map, ("USDMEP", "ARS"), date.fromisoformat(as_of))
    contrib = net_contributions(entries)
    delta_usd = contrib.get("USD", 0.0) - float(base.get("contributions_usd", 0))
    delta_ars = contrib.get("ARS", 0.0) - float(base.get("contributions_ars", 0))
    delta = delta_usd + (delta_ars / float(mep) if mep else 0.0)

    for row, expr, key in (("COST BASIS", "COST(position)", "cost_usd"), ("TOTAL VALUE", "VALUE(position)", "value_usd")):
        actual = scalar(entries, options,
                        f"SELECT CONVERT(SUM({expr}), 'USDMEP', {as_of}) WHERE account ~ '^Assets'")
        expected = float(base.get(key, 0)) + delta
        if actual is None or expected <= 0:
            r.fail(f"{row} - no value (actual {actual}, expected {expected:.2f})")
            continue
        off = abs(actual - expected) / expected * 100
        r.check(off <= band,
                f"{row} - US${actual:,.2f} within +/-{band:g}% of expected US${expected:,.2f}",
                f"{row} - US${actual:,.2f} is {off:.1f}% from expected US${expected:,.2f}; recalibrate baselines after a structural change")

    plug = scalar(entries, options,
                  f"SELECT CONVERT(SUM(position), 'USDMEP', {as_of}) WHERE account = 'Equity:Reconciliation'") or 0.0
    plug_max = float(cfg.get("plug_max_usd", 300))
    r.check(abs(plug) < plug_max, f"PLUG - Equity:Reconciliation US${plug:,.2f} (< US${plug_max:,.0f})",
            f"PLUG - Equity:Reconciliation US${plug:,.2f} >= US${plug_max:,.0f}")

    opened = {e.account for e in entries if isinstance(e, bdata.Open)}
    for account in cfg.get("required_accounts", []):
        r.check(account in opened, f"INVENTORY - {account}", f"INVENTORY - {account} not found")
    used = {p.units.currency for e in entries if isinstance(e, bdata.Transaction) for p in e.postings}
    forbidden = sorted(used & set(cfg.get("forbidden_commodities", [])))
    r.check(not forbidden, "INVENTORY - no forbidden commodity", f"INVENTORY - forbidden commodities: {forbidden}")

    years = {e.date.year for e in entries if isinstance(e, bdata.Transaction)
             and any(p.account == "Income:Contributions" for p in e.postings)}
    need = int(cfg.get("min_contribution_years", 1))
    r.check(len(years) >= need, f"TRAJECTORY - contributions in {len(years)} year(s): {sorted(years)}",
            f"TRAJECTORY - contributions in {len(years)} year(s), need {need}")

    _, rows = query.run_query(entries, options,
                              f"SELECT account, CONVERT(COST(SUM(position)), 'USDMEP', {as_of}), "
                              f"CONVERT(VALUE(SUM(position)), 'USDMEP', {as_of}) "
                              f"WHERE account ~ '^Assets' GROUP BY account")
    missing = [acct for acct, cost, value in rows if not cost.is_empty() and (inv_value(cost) is None or inv_value(value) is None)]
    r.check(not missing, f"P/L - {len(rows)} asset account(s) report cost and value",
            f"P/L - no cost or value for {missing}")

    price_dates = [e.date for e in entries if isinstance(e, bdata.Price) and e.currency == "USDMEP"
                   and e.date <= date.fromisoformat(as_of)]
    max_age = int(cfg.get("max_price_age_business_days", 2))
    if not price_dates:
        r.fail("FRESHNESS - no USDMEP price")
    else:
        latest = max(price_dates)
        age = pricebook.business_days_since(latest, date.fromisoformat(as_of))
        r.check(age <= max_age, f"FRESHNESS - USDMEP dated {latest} ({age} business day(s) old)",
                f"FRESHNESS - USDMEP dated {latest} is {age} business days old (max {max_age})")

    print()
    if r.failures:
        print(f"RESULT: FAIL - {r.failures} row(s) failed")
        return 1
    print("RESULT: PASS - all rows green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
