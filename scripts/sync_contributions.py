#!/usr/bin/env python3
"""Rebuild the ledger-derived rows of the contributions CSV.

The CSV (CONTRIBUTIONS_CSV) has columns ``date,cumulative_ars,source`` and two kinds of rows:

- ``import`` rows: history from before the ledger existed. They are kept as they are.
- ``ledger`` rows: one per Income:Contributions posting, written by this script.

The anchor is the last import row: its cumulative ARS already includes every contribution
up to its date. Every ledger row is rebuilt from the postings dated after the anchor, so a
contribution recorded with a past date lands in its place and the totals after it are
recomputed. The file is rewritten only when the rebuilt rows differ.

Postings follow the income sign convention (a contribution is negative), so the sign is
flipped: contributions add, withdrawals subtract. USD postings convert to ARS at the blue
sell rate of their date (FX_HISTORY_CSV), because the benchmark this CSV feeds measures
pesos in informal dollars. A posting with no blue rate within 3 days is left out with a
warning and enters on the first run after the rate is available.

Usage:
    uv run python scripts/sync_contributions.py
"""

from __future__ import annotations

import csv
import io
import os
import sys
from pathlib import Path

from beancount import loader
from beancount.core import data as bdata

from scripts import config
from scripts.portfolio import blue_rate_on, load_blue_rates

FIELDS = ["date", "cumulative_ars", "source"]
CONTRIBUTIONS_ACCOUNT = "Income:Contributions"


def read_contributions_from_ledger(ledger_file: Path | None = None) -> list[tuple[str, float, str]]:
    """(date, amount, currency) of every contribution posting in ARS or USD, by date.

    Raises RuntimeError when the ledger loads with errors: the CSV is rebuilt from this
    list, so a partial ledger must never stand in for the real one.
    """
    path = ledger_file or config.ledger_file()
    entries, errors, _ = loader.load_file(str(path))
    if errors:
        raise RuntimeError(f"ledger {path} loaded with {len(errors)} error(s); first: {errors[0].message}")
    rows = []
    for entry in entries:
        if not isinstance(entry, bdata.Transaction):
            continue
        for posting in entry.postings:
            if posting.account == CONTRIBUTIONS_ACCOUNT and posting.units.currency in ("ARS", "USD"):
                rows.append((entry.date.isoformat(), -float(posting.units.number), posting.units.currency))
    rows.sort(key=lambda r: r[0])
    return rows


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
    rates: dict[str, float],
    anchor_date: str | None,
    anchor_value: float,
) -> list[dict]:
    rows = []
    cumulative = anchor_value
    for date_iso, amount, currency in contributions:
        if anchor_date is not None and date_iso <= anchor_date:
            continue
        rate = blue_rate_on(date_iso, rates)
        if not rate:
            print(f"[WARN] no blue rate within 3 days of {date_iso}; skipping {amount:.2f} {currency}")
            continue
        cumulative += amount * rate if currency == "USD" else amount
        rows.append({"date": date_iso, "cumulative_ars": f"{cumulative:.2f}", "source": "ledger"})
    return rows


def render(rows: list[dict]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, lineterminator="\n", extrasaction="ignore")
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def sync_contributions(
    csv_path: Path | None = None,
    fx_history_path: Path | None = None,
    ledger_file: Path | None = None,
) -> int:
    """Rebuild the ledger rows. Returns how many rows were added, removed or changed."""
    csv_path = csv_path or config.contributions_csv()
    imported, current = read_csv(csv_path)
    anchor_date = imported[-1]["date"] if imported else None
    anchor_value = float(imported[-1]["cumulative_ars"]) if imported else 0.0

    rebuilt = build_ledger_rows(
        read_contributions_from_ledger(ledger_file),
        load_blue_rates(fx_history_path),
        anchor_date,
        anchor_value,
    )
    key = lambda r: (r["date"], r["cumulative_ars"])  # noqa: E731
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
