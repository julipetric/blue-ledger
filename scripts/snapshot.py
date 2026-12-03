#!/usr/bin/env python3
"""Idempotent JSONL snapshot log of daily portfolio totals.

One record per Argentine calendar date: {"date", "total_usd_mep", "total_ars", "source"}.

- The snapshot date is the date in Buenos Aires (ART). The pipeline runs in the evening
  ART, which is already the next day in UTC; using the UTC date would record the wrong
  market day.
- A record holds the portfolio of its date: the entries dated up to that day, valued at
  that day's prices (totals_at()), so it depends only on the ledger, not on when it runs.
- The ledger also takes entries dated in the past (a contribution recorded days later),
  so refresh_snapshots() recomputes the "pipeline" records and rewrites the ones whose
  totals changed. Records from another source ("import": history from before the ledger)
  are never recomputed.
- Writing a date that is already logged is a no-op; a future date is rejected, since its
  prices do not exist yet.

Usage:
    uv run python scripts/snapshot.py                         # write today's record
    uv run python scripts/snapshot.py --refresh [--since DATE] [--dry-run]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from scripts import config, lenses
from scripts.lenses import LensConfig
from scripts.portfolio import compute_totals, load_ledger

def market_today(cfg: LensConfig | None = None) -> str:
    """Today's date in the lenses' timezone: the day whose market prices a run records."""
    zone = ZoneInfo((cfg or lenses.load()).timezone)
    return datetime.now(tz=zone).date().isoformat()


def snapshot_exists(date_str: str, log_path: Path) -> bool:
    """True when the log has a record for `date_str`. Lines that are not JSON objects are skipped."""
    if not log_path.exists():
        return False
    for line in log_path.read_text(encoding="utf-8").splitlines():
        try:
            record = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict) and record.get("date") == date_str:
            return True
    return False


def totals_at(entries, options, date_str: str) -> dict:
    """compute_totals() for the portfolio of `date_str`: entries up to it, its prices."""
    target = date.fromisoformat(date_str)
    return compute_totals([e for e in entries if e.date <= target], options, as_of=date_str)


def make_record(entries, options, date_str: str, source: str = "pipeline") -> dict:
    totals = totals_at(entries, options, date_str)
    return {
        "date": date_str,
        "total_usd_mep": totals["total_usd_mep"],
        "total_ars": totals["total_ars"],
        "source": source,
    }


def write_snapshot(date_str: str | None = None, log_path: Path | None = None) -> bool:
    """Append the record of `date_str` (default: today in the market timezone). False when already logged."""
    date_str = date_str or market_today()
    log_path = log_path or config.snapshot_log()
    if date_str > market_today():
        raise ValueError(f"future-dated snapshot rejected: {date_str} > {market_today()}")
    if snapshot_exists(date_str, log_path):
        print(f"[INFO] Snapshot for {date_str} already present; skipping.")
        return False

    entries, options = load_ledger()
    record = make_record(entries, options, date_str)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(record) + "\n")
    print(f"[INFO] Snapshot written: {record}")
    return True


def refresh_snapshots(log_path: Path | None = None, since: str | None = None, dry_run: bool = False) -> list[dict]:
    """Recompute the pipeline records (from `since` on) and rewrite those that changed.

    Every other line, including unparseable ones, is kept byte for byte. The file is
    rewritten atomically and only when something changed.

    Returns one dict per changed record: date, old and new totals.
    """
    log_path = log_path or config.snapshot_log()
    if not log_path.exists():
        return []
    lines = log_path.read_text(encoding="utf-8").splitlines()
    entries, options = load_ledger()

    changes: list[dict] = []
    new_lines: list[str] = []
    for line in lines:
        try:
            record = json.loads(line) if line.strip() else None
        except json.JSONDecodeError:
            record = None
        if (
            not isinstance(record, dict)
            or record.get("source") != "pipeline"
            or (since is not None and record.get("date", "") < since)
        ):
            new_lines.append(line)
            continue
        totals = totals_at(entries, options, record["date"])
        if totals["total_usd_mep"] == record.get("total_usd_mep") and totals["total_ars"] == record.get("total_ars"):
            new_lines.append(line)
            continue
        changes.append({
            "date": record["date"],
            "old_usd_mep": record.get("total_usd_mep"),
            "new_usd_mep": totals["total_usd_mep"],
            "old_ars": record.get("total_ars"),
            "new_ars": totals["total_ars"],
        })
        record["total_usd_mep"] = totals["total_usd_mep"]
        record["total_ars"] = totals["total_ars"]
        new_lines.append(json.dumps(record))

    if changes and not dry_run:
        tmp_path = log_path.with_name(log_path.name + ".tmp")
        tmp_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8", newline="\n")
        os.replace(tmp_path, log_path)
    return changes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Write or refresh the portfolio snapshot log.")
    parser.add_argument("--refresh", action="store_true", help="recompute pipeline records instead of writing today's")
    parser.add_argument("--since", help="with --refresh: first date to recompute (YYYY-MM-DD)")
    parser.add_argument("--dry-run", action="store_true", help="with --refresh: report without writing")
    args = parser.parse_args(argv)

    if args.refresh:
        changed = refresh_snapshots(since=args.since, dry_run=args.dry_run)
        for c in changed:
            print(f"  {c['date']}  USDMEP {c['old_usd_mep']} -> {c['new_usd_mep']}  ARS {c['old_ars']} -> {c['new_ars']}")
        print(f"[OK] {len(changed)} pipeline record(s) {'would change' if args.dry_run else 'changed'}.")
    else:
        write_snapshot()
    return 0


if __name__ == "__main__":
    sys.exit(main())
