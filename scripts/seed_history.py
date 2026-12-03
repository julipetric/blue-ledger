#!/usr/bin/env python3
"""One-time backfill of history that predates the ledger.

Two independent jobs:

--import CSV      Append portfolio totals from before the ledger existed to the snapshot
                  log, as records with source "import" (scripts/snapshot.py never
                  recomputes those). The CSV has a date column and one column per lens id.
                  Rows whose date is already logged are skipped; rows whose planning-lens
                  total falls outside [--min, --max] are skipped as implausible.

--fetch-history ID
                  Download the rate history of cash benchmark ID, from --since on, into
                  FX_HISTORY_CSV under the benchmark's column.

Usage:
    uv run python scripts/seed_history.py --import totals.csv [--min N] [--max N] [--dry-run]
    uv run python scripts/seed_history.py --fetch-history ID [--since 2022-01-01]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

from scripts import config, fetch_prices, lenses
from scripts.lenses import LensConfig
from scripts.snapshot import snapshot_exists


def import_totals(
    csv_path: Path, log_path: Path, cfg: LensConfig,
    minimum: float | None = None, maximum: float | None = None, dry_run: bool = False,
) -> int:
    with csv_path.open(newline="", encoding="utf-8") as f:
        rows = sorted(csv.DictReader(f), key=lambda r: r["date"])
    lines = []
    for row in rows:
        date_str = row["date"].strip()
        totals = {lens: round(float(row[lens]), 2) for lens in cfg.ids if row.get(lens)}
        value = totals.get(cfg.planning)
        if value is not None and (
            (minimum is not None and value < minimum) or (maximum is not None and value > maximum)
        ):
            print(f"[SKIP] {date_str}: {value:,.2f} {cfg.planning} outside plausibility bounds")
            continue
        if not totals or snapshot_exists(date_str, log_path):
            continue
        lines.append(json.dumps({"date": date_str, "totals": totals, "source": "import"}))
    if lines and not dry_run:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
    return len(lines)


def write_history(rates: list[tuple[str, float]], column: str, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(["date", column])
        writer.writerows(rates)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill pre-ledger history.")
    parser.add_argument("--import", dest="import_csv", type=Path, help="CSV of date and one column per lens")
    parser.add_argument("--min", type=float)
    parser.add_argument("--max", type=float)
    parser.add_argument("--fetch-history", metavar="ID", help="cash benchmark whose rate history to download")
    parser.add_argument("--since", default="2022-01-01")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if not args.import_csv and not args.fetch_history:
        parser.error("nothing to do: pass --import and/or --fetch-history")
    cfg = lenses.load()
    if args.import_csv:
        n = import_totals(args.import_csv, config.snapshot_log(), cfg, args.min, args.max, args.dry_run)
        print(f"[OK] {n} imported record(s){' (dry run)' if args.dry_run else ''}")
    if args.fetch_history:
        benchmark = next((b for b in cfg.benchmarks if b.id == args.fetch_history and b.history and b.column), None)
        if benchmark is None:
            parser.error(f"{args.fetch_history}: not a benchmark with a history source and a column")
        rates = fetch_prices.fetch_history(benchmark.history, args.since)
        if not args.dry_run:
            write_history(rates, benchmark.column, config.fx_history_csv())
        print(f"[OK] {len(rates)} rate(s) since {args.since}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
