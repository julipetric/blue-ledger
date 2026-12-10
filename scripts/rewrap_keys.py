#!/usr/bin/env python3
"""Re-wrap every user's data key under the first `DATA_MASTER_KEY` entry.

    uv run python scripts/rewrap_keys.py [--dry-run]

Rotating the master key means putting a new entry first in `DATA_MASTER_KEY` (every entry can
unwrap, only the first wraps) and keeping the old entries until no stored key names them. This
script finishes the rotation: it opens each wrapped data key in `books.data_key` with the
master key it names and seals it again under the first entry. The data key itself, and so every
value encrypted under it, is unchanged.

Run it only after the new `DATA_MASTER_KEY`, with the same value, is deployed to the API: the
API then opens every key the script writes.

Each new wrapping is opened again with the first entry and compared to the data key before it
is stored; a row whose round trip differs is left untouched and counted as failed. A key that
already names the first entry is opened too, so a run that reports `failed 0` proves that every
stored key opens with the current `DATA_MASTER_KEY`.

It connects as the owner role (DATABASE_ADMIN_URL), because the keys of all users are read.
Each book is handled in its own transaction under a row lock, so a run can be repeated or
interrupted at any point: a key that already names the first entry and opens is left alone.
With `--dry-run` nothing is written; the counts say what a real run would do.

Prints `rewrapped`, `current` (already under the first entry and opening with it) and `failed`
(a key that does not open, or whose new wrapping does not round-trip) counts, never a key or a
user. Exits 1 when any key failed or the
configuration is unusable, so the old entries are removed from `DATA_MASTER_KEY` only after a
run that reports `failed 0`.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass

from backend import crypt, db


@dataclass
class Counts:
    rewrapped: int = 0
    current: int = 0
    failed: int = 0


def rewrap_all(*, dry_run: bool = False) -> Counts:
    """Re-wrap every stored data key under the first master key; `Counts` of what happened."""
    first = crypt.first_kid()
    with db.admin_tx() as conn:
        owners = [row[0] for row in conn.execute(
            "select user_id from books where data_key is not null order by user_id").fetchall()]
    counts = Counts()
    for user_id in owners:
        _rewrap_one(user_id, first, dry_run, counts)
    return counts


def _rewrap_one(user_id: uuid.UUID, first: str, dry_run: bool, counts: Counts) -> None:
    with db.admin_tx() as conn:
        row = conn.execute("select data_key from books where user_id = %s for update", (user_id,)).fetchone()
        if row is None or row[0] is None:
            return
        wrapped = row[0]
        try:
            key = crypt.unwrap(wrapped)
        except crypt.Undecryptable:
            counts.failed += 1
            return
        if crypt.current_kid(wrapped) == first:
            counts.current += 1
            return
        rewrapped = crypt.wrap(key)
        try:
            round_trip = crypt.unwrap(rewrapped)
        except crypt.Undecryptable:
            round_trip = None
        if round_trip != key or crypt.current_kid(rewrapped) != first:
            counts.failed += 1
            return
        if not dry_run:
            conn.execute("update books set data_key = %s where user_id = %s", (rewrapped, user_id))
        counts.rewrapped += 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--dry-run", action="store_true", help="count what would change; write nothing")
    args = parser.parse_args(argv)
    try:
        counts = rewrap_all(dry_run=args.dry_run)
    except (RuntimeError, db.Unavailable) as exc:
        print(f"[STOP] {exc}", file=sys.stderr)
        return 1
    verb = "would rewrap" if args.dry_run else "rewrapped"
    print(f"{verb} {counts.rewrapped}, current {counts.current}, failed {counts.failed}")
    return 1 if counts.failed else 0


if __name__ == "__main__":
    sys.exit(main())
