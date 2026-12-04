#!/usr/bin/env python3
"""Rebuild the ledger rows of the contributions CSV from the ledger.

CONTRIBUTIONS_CSV (columns date,cumulative,source) holds the running total of money put in,
in the base currency; the benchmark reads it. Rows whose source is not "ledger" (history
imported from before the ledger) are kept as they are, and the last of them anchors the
rebuild: only postings dated after it count.

A contribution in another currency converts to base on its date: at the history rate of a
cash benchmark that names that currency, else at the ledger's price. One with no rate is
skipped with a warning and enters the next time its rate exists.

Usage:
    uv run python scripts/sync_contributions.py
"""

from __future__ import annotations

import csv
import io
import os
import sys
from datetime import date
from pathlib import Path
from typing import Callable

from beancount import loader
from beancount.core import data as bdata
from beancount.core import prices as bprices

from scripts import config, lenses
from scripts.lenses import LensConfig
from scripts.portfolio import load_rate_history, rate_on

FIELDS = ["date", "cumulative", "source"]
CONTRIBUTIONS_ACCOUNT = "Income:Contributions"


def read_contributions_from_ledger(ledger_file: Path | None = None) -> tuple[list[tuple[str, float, str]], list]:
    """([(date, amount, currency)] of every contribution posting, by date; the ledger entries).

    Raises RuntimeError when the ledger loads with errors: the CSV is rebuilt from this
    list, so a partial ledger must never stand in for the real one.
    """
    path = ledger_file or config.ledger_file()
    entries, errors, _ = loader.load_file(str(path))
    if errors:
        raise RuntimeError(f"ledger {path} loaded with {len(errors)} error(s); first: {errors[0].message}")
    return contributions_in(entries), entries


def contributions_in(entries) -> list[tuple[str, float, str]]:
    """[(date, amount, currency)] of every posting to the contributions account, by date.

    The amount is positive for money in: the account is an income account, so a deposit
    posts a negative number to it.
    """
    rows = []
    for entry in entries:
        if not isinstance(entry, bdata.Transaction):
            continue
        for posting in entry.postings:
            if posting.account == CONTRIBUTIONS_ACCOUNT and posting.units is not None:
                rows.append((entry.date.isoformat(), -float(posting.units.number), posting.units.currency))
    rows.sort(key=lambda r: r[0])
    return rows


def base_converter(cfg: LensConfig, entries, history_path: Path | None = None) -> Callable:
    """to_base(date, amount, currency) -> amount in base, or None when there is no rate."""
    price_map = bprices.build_price_map(entries)
    histories = {
        b.currency: load_rate_history(b.column, history_path)
        for b in cfg.benchmarks if b.kind == "cash" and b.column and b.currency
    }

    def to_base(date_iso: str, amount: float, currency: str) -> float | None:
        if currency == cfg.base:
            return amount
        if currency in histories:
            rate = rate_on(date_iso, histories[currency])
        else:
            _, rate = bprices.get_price(price_map, (currency, cfg.base), date.fromisoformat(date_iso))
        return amount * float(rate) if rate else None

    return to_base


def read_csv(path: Path) -> tuple[list[dict], list[dict]]:
    """Split the CSV into (import rows, ledger rows), each in file order."""
    if not path.exists():
        return [], []
    with path.open(newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    imported = [r for r in rows if r.get("source") != "ledger"]
    ledger = [r for r in rows if r.get("source") == "ledger"]
    return imported, ledger


def build_ledger_rows(
    contributions: list[tuple[str, float, str]],
    to_base: Callable,
    anchor_date: str | None,
    anchor_value: float,
) -> list[dict]:
    rows = []
    cumulative = anchor_value
    for date_iso, amount, currency in contributions:
        if anchor_date is not None and date_iso <= anchor_date:
            continue
        converted = to_base(date_iso, amount, currency)
        if converted is None:
            print(f"[WARN] no rate for {date_iso}; skipping {amount:.2f} {currency}")
            continue
        cumulative += converted
        rows.append({"date": date_iso, "cumulative": f"{cumulative:.2f}", "source": "ledger"})
    return rows


def render(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def sync_contributions(
    csv_path: Path | None = None,
    history_path: Path | None = None,
    ledger_file: Path | None = None,
    cfg: LensConfig | None = None,
) -> int:
    """Rebuild the ledger rows. Returns how many rows were added, removed or changed."""
    csv_path = csv_path or config.contributions_csv()
    cfg = cfg or lenses.load()
    imported, current = read_csv(csv_path)
    anchor_date = imported[-1]["date"] if imported else None
    anchor_value = float(imported[-1]["cumulative"]) if imported else 0.0

    contributions, entries = read_contributions_from_ledger(ledger_file)
    rebuilt = build_ledger_rows(contributions, base_converter(cfg, entries, history_path), anchor_date, anchor_value)
    key = lambda r: (r["date"], r["cumulative"])  # noqa: E731
    old_keys = [key(r) for r in current]
    new_keys = [key(r) for r in rebuilt]
    changed = sum(1 for i in range(max(len(old_keys), len(new_keys)))
                  if (old_keys[i] if i < len(old_keys) else None) != (new_keys[i] if i < len(new_keys) else None))
    if changed == 0 and csv_path.exists():
        return 0

    csv_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = csv_path.with_name(csv_path.name + ".tmp")
    tmp.write_text(render(imported + rebuilt), encoding="utf-8", newline="\n")
    os.replace(tmp, csv_path)
    return changed


def main() -> int:
    n = sync_contributions()
    print(f"[OK] {n} contribution row(s) synced.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
