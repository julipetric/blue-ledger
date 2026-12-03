"""Data locations and the valuation date.

Every data path comes from an environment variable. Unset variables fall back to the
synthetic dataset in ``demo/``, resolved against the repository root so commands work from
any working directory. A variable that is set is used as given (relative paths resolve
against the current working directory).

Values are read on every call, never cached at import time, so a test or a long-running
process sees the environment as it is when the value is needed.

| Variable          | Default                                  | Contents                          |
|-------------------|------------------------------------------|-----------------------------------|
| LEDGER_FILE       | demo/ledger/main.beancount               | root beancount file               |
| YEAR_FILE         | <ledger dir>/<valuation year>.beancount  | journal the validation gate appends to |
| PRICES_DIR        | demo/prices                              | yearly price files (<year>.beancount) |
| PLAN_FILE         | demo/plan.yaml                           | targets, rules, ladder, milestones |
| BUCKETS_FILE      | demo/buckets.yaml                        | bucket membership and display     |
| PRICING_FILE      | demo/pricing.yaml                        | price sources per commodity       |
| CHECK_FILE        | demo/check.yaml                          | baselines for scripts/check.py    |
| SNAPSHOT_LOG      | demo/snapshots/portfolio_log.jsonl       | daily totals                      |
| FX_HISTORY_CSV    | demo/fx_history.csv                      | informal-dollar (blue) sell rate  |
| CONTRIBUTIONS_CSV | demo/contributions.csv                   | cumulative ARS contributed        |
| PENDING_DIR       | pending                                  | draft scratch for the agent       |
| VALUATION_DATE    | DEMO_END for the demo, else today        | date every valuation uses         |
"""

from __future__ import annotations

import os
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEMO_DIR = REPO_ROOT / "demo"
DEMO_START = "2023-01-01"
DEMO_END = "2026-11-30"


def _path(var: str, default: Path) -> Path:
    value = os.environ.get(var)
    return Path(value) if value else default


def ledger_file() -> Path:
    return _path("LEDGER_FILE", DEMO_DIR / "ledger" / "main.beancount")


def year_file(year: int | None = None) -> Path:
    """Journal that receives appended entries: YEAR_FILE, or the ledger's file for `year`."""
    value = os.environ.get("YEAR_FILE")
    if value:
        return Path(value)
    if year is None:
        year = date.fromisoformat(valuation_date()).year
    return ledger_file().parent / f"{year}.beancount"


def prices_dir() -> Path:
    return _path("PRICES_DIR", DEMO_DIR / "prices")


def prices_file(year: int) -> Path:
    return prices_dir() / f"{year}.beancount"


def plan_file() -> Path:
    return _path("PLAN_FILE", DEMO_DIR / "plan.yaml")


def buckets_file() -> Path:
    return _path("BUCKETS_FILE", DEMO_DIR / "buckets.yaml")


def pricing_file() -> Path:
    return _path("PRICING_FILE", DEMO_DIR / "pricing.yaml")


def check_file() -> Path:
    return _path("CHECK_FILE", DEMO_DIR / "check.yaml")


def snapshot_log() -> Path:
    return _path("SNAPSHOT_LOG", DEMO_DIR / "snapshots" / "portfolio_log.jsonl")


def fx_history_csv() -> Path:
    return _path("FX_HISTORY_CSV", DEMO_DIR / "fx_history.csv")


def contributions_csv() -> Path:
    return _path("CONTRIBUTIONS_CSV", DEMO_DIR / "contributions.csv")


def pending_dir() -> Path:
    return _path("PENDING_DIR", REPO_ROOT / "pending")


def valuation_date() -> str:
    """ISO date every valuation uses.

    VALUATION_DATE when set. Otherwise, with LEDGER_FILE unset the engine reads the bundled
    demo, a fixed dataset that ends on DEMO_END, and values it on that date so every
    output derived from it is reproducible. With a ledger of one's own, today.
    """
    value = os.environ.get("VALUATION_DATE")
    if value:
        return date.fromisoformat(value).isoformat()
    if not os.environ.get("LEDGER_FILE"):
        return DEMO_END
    return date.today().isoformat()
