#!/usr/bin/env python3
"""Ledger health gate: one command that confirms the books load and key invariants hold.

Rows (all must pass), with amounts in the plan's lens:

1. LOAD           The ledger loads with zero errors (opens precede use, balances hold,
                  tolerances are met). Later rows are meaningless without it, so a failure
                  here stops the check.
2. COST BASIS     Total cost is within ±band_pct of the expected figure.
3. TOTAL VALUE    Total market value is within ±band_pct of the expected figure.
                  Expected = the baseline measured on baseline.date plus the net
                  contributions recorded since, at the valuation date's rates: a
                  contribution moves cost and value by its own amount, so only market moves
                  and modeling errors count against the band. A larger move means a
                  structural change; measure new baselines then (all on the same day).
4. PLUG           Equity:Reconciliation, the visible reconciliation plug, stays below
                  plug_max. A larger plug is a modeling error, not rounding.
5. INVENTORY      Every required account exists, and no forbidden commodity appears.
6. TRAJECTORY     Contributions span at least min_contribution_years calendar years.
7. P/L            Every asset account with a balance reports both cost and market value.
8. FRESHNESS      The latest price of every rate lens is at most
                  max_price_age_business_days business days of the lenses' market calendar
                  older than the valuation date.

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

from scripts import bql, config, lenses, pricebook
from scripts.portfolio import converted, planning_lens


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


def total(entries, options, sql: str, lens: str) -> float | None:
    """The converted number of a one-cell query, 0 when empty, None without a price path."""
    _, rows = bql.run_query(entries, options, sql)
    if not rows:
        return 0.0
    try:
        value = converted(rows[0][0], lens, "health check")
    except RuntimeError:
        return None
    return float(value) if value is not None else 0.0


def net_contributions(entries) -> dict[str, float]:
    """Net contributions by currency, positive for money in."""
    totals: dict[str, float] = {}
    for entry in entries:
        if isinstance(entry, bdata.Transaction):
            for p in entry.postings:
                if p.account == "Income:Contributions":
                    totals[p.units.currency] = totals.get(p.units.currency, 0.0) - float(p.units.number)
    return totals


def contributed_since(entries, baseline: dict, lens: str, day: date) -> float | None:
    """Contributions recorded after the baseline, in `lens` at the rates of `day`."""
    price_map = bprices.build_price_map(entries)
    before = baseline.get("contributions") or {}
    now = net_contributions(entries)
    delta = 0.0
    for currency in set(before) | set(now):
        amount = now.get(currency, 0.0) - float(before.get(currency, 0))
        if currency != lens:
            _, rate = bprices.get_price(price_map, (currency, lens), day)
            if not rate:
                return None
            amount *= float(rate)
        delta += amount
    return delta


def main() -> int:
    cfg = yaml.safe_load(config.check_file().read_text(encoding="utf-8")) or {}
    ledger = config.ledger_file()
    as_of = config.valuation_date()
    day = date.fromisoformat(as_of)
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

    lens_cfg = lenses.load()
    plan = yaml.safe_load(config.plan_file().read_text(encoding="utf-8")) or {}
    lens = planning_lens(plan, lens_cfg)

    # Rows 2-3: cost and value against baseline + contributions since.
    base = cfg.get("baseline", {})
    delta = contributed_since(entries, base, lens, day)
    for row, expr, key in (("COST BASIS", "COST(position)", "cost"), ("TOTAL VALUE", "VALUE(position)", "value")):
        actual = total(entries, options,
                       f"SELECT CONVERT(SUM({expr}), '{lens}', {as_of}) WHERE account ~ '^Assets'", lens)
        expected = float(base.get(key, 0)) + delta if delta is not None else 0.0
        if actual is None or delta is None or expected <= 0:
            r.fail(f"{row} - no value in {lens} (actual {actual}, expected {expected:.2f})")
            continue
        off = abs(actual - expected) / expected * 100
        r.check(off <= band,
                f"{row} - {actual:,.2f} {lens} within +/-{band:g}% of expected {expected:,.2f}",
                f"{row} - {actual:,.2f} {lens} is {off:.1f}% from expected {expected:,.2f}; recalibrate baselines after a structural change")

    plug = total(entries, options,
                 f"SELECT CONVERT(SUM(position), '{lens}', {as_of}) WHERE account = 'Equity:Reconciliation'", lens)
    plug_max = float(cfg.get("plug_max", 300))
    r.check(plug is not None and abs(plug) < plug_max,
            f"PLUG - Equity:Reconciliation {plug or 0:,.2f} {lens} (< {plug_max:,.0f})",
            f"PLUG - Equity:Reconciliation {plug} {lens}, limit {plug_max:,.0f}")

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

    _, rows = bql.run_query(entries, options,
                              f"SELECT account, CONVERT(COST(SUM(position)), '{lens}', {as_of}), "
                              f"CONVERT(VALUE(SUM(position)), '{lens}', {as_of}) "
                              f"WHERE account ~ '^Assets' GROUP BY account")
    missing = []
    for account, cost, value in rows:
        try:
            if not cost.is_empty() and None in (converted(cost, lens, account), converted(value, lens, account)):
                missing.append(account)
        except RuntimeError:
            missing.append(account)
    r.check(not missing, f"P/L - {len(rows)} asset account(s) report cost and value",
            f"P/L - no cost or value for {missing}")

    max_age = int(cfg.get("max_price_age_business_days", 2))
    for commodity in [item.id for item in lens_cfg.of_kind("rate")] or [lens_cfg.base]:
        dated = [e.date for e in entries if isinstance(e, bdata.Price) and e.currency == commodity and e.date <= day]
        if not dated:
            r.fail(f"FRESHNESS - no {commodity} price")
            continue
        latest = max(dated)
        age = pricebook.business_days_since(latest, day, lens_cfg.market_calendar)
        r.check(age <= max_age, f"FRESHNESS - {commodity} dated {latest} ({age} business day(s) old)",
                f"FRESHNESS - {commodity} dated {latest} is {age} business days old (max {max_age})")

    print()
    if r.failures:
        print(f"RESULT: FAIL - {r.failures} row(s) failed")
        return 1
    print("RESULT: PASS - all rows green")
    return 0


if __name__ == "__main__":
    sys.exit(main())
