#!/usr/bin/env python3
"""One-time backfill of history that predates the ledger.

Two independent jobs:

--import CSV    Append portfolio totals from before the ledger existed to the snapshot
                log, as records with source "import" (scripts/snapshot.py never
                recomputes those). The CSV has columns date,total_usd_mep,total_ars.
                Rows whose date is already logged are skipped; rows outside
                [--min-usd, --max-usd] are skipped as implausible when the bounds are given.

--fetch-blue    Download the informal-dollar (blue) sell-rate history from ArgentinaDatos
                into FX_HISTORY_CSV (columns date,blue_sell), from --since on.

Usage:
    uv run python scripts/seed_history.py --import totals.csv [--min-usd N] [--max-usd N] [--dry-run]
    uv run python scripts/seed_history.py --fetch-blue [--since 2022-01-01]
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path

import httpx

from scripts import config
from scripts.snapshot import snapshot_exists

BLUE_API_URL = "https://api.argentinadatos.com/v1/cotizaciones/dolares/blue"
USER_AGENT = "blue-ledger/0.1"


def import_totals(csv_path: Path, log_path: Path, min_usd: float | None, max_usd: float | None, dry_run: bool) -> int:
    written = 0
    with csv_path.open(newline="", encoding="utf-8") as f:
        rows = sorted(csv.DictReader(f), key=lambda r: r["date"])
    lines = []
    for row in rows:
        date_str = row["date"].strip()
        usd, ars = float(row["total_usd_mep"]), float(row["total_ars"])
        if (min_usd is not None and usd < min_usd) or (max_usd is not None and usd > max_usd):
            print(f"[SKIP] {date_str}: US${usd:,.2f} outside plausibility bounds")
            continue
        if snapshot_exists(date_str, log_path):
            continue
        lines.append(json.dumps({"date": date_str, "total_usd_mep": round(usd, 2),
                                 "total_ars": round(ars, 2), "source": "import"}))
        written += 1
    if lines and not dry_run:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8", newline="\n") as f:
            f.write("\n".join(lines) + "\n")
    return written


def fetch_blue_history(since: str) -> list[dict]:
    resp = httpx.get(BLUE_API_URL, headers={"User-Agent": USER_AGENT}, timeout=20)
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code} from {BLUE_API_URL}")
    rows = [
        {"date": item["fecha"], "blue_sell": float(item["venta"])}
        for item in resp.json()
        if item.get("fecha", "") >= since and item.get("venta")
    ]
    return sorted(rows, key=lambda r: r["date"])


def write_blue_csv(rows: list[dict], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["date", "blue_sell"], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Backfill pre-ledger history.")
    parser.add_argument("--import", dest="import_csv", type=Path, help="CSV of date,total_usd_mep,total_ars")
    parser.add_argument("--min-usd", type=float)
    parser.add_argument("--max-usd", type=float)
    parser.add_argument("--fetch-blue", action="store_true")
    parser.add_argument("--since", default="2022-01-01")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    if not args.import_csv and not args.fetch_blue:
        parser.error("nothing to do: pass --import and/or --fetch-blue")
    if args.import_csv:
        n = import_totals(args.import_csv, config.snapshot_log(), args.min_usd, args.max_usd, args.dry_run)
        print(f"[OK] {n} imported record(s){' (dry run)' if args.dry_run else ''}")
    if args.fetch_blue:
        rows = fetch_blue_history(args.since)
        if not args.dry_run:
            write_blue_csv(rows, config.fx_history_csv())
        print(f"[OK] {len(rows)} blue rate(s) since {args.since}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
