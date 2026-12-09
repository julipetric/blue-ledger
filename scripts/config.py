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
| LENSES_FILE       | demo/lenses.yaml                         | currency lenses and benchmarks    |
| PLAN_FILE         | demo/plan.yaml                           | lens choices, goals, rules, targets |
| BUCKETS_FILE      | demo/buckets.yaml                        | bucket membership and display     |
| PRICING_FILE      | demo/pricing.yaml                        | price sources per commodity       |
| CHECK_FILE        | demo/check.yaml                          | baselines for scripts/check.py    |
| SNAPSHOT_LOG      | demo/snapshots/portfolio_log.jsonl       | daily totals                      |
| FX_HISTORY_CSV    | demo/fx_history.csv                      | rate history of a cash benchmark  |
| CONTRIBUTIONS_CSV | demo/contributions.csv                   | cumulative base currency contributed |
| PENDING_DIR       | pending                                  | draft scratch for the agent       |
| VALUATION_DATE    | DEMO_END for the demo, else today        | date every valuation uses         |
| CONFIG_WRITABLE   | unset                                    | `1` lets the API save settings    |
| DATABASE_URL      | POSTGRES_URL, else unset                 | Postgres connection string        |
| DATABASE_URL (API) | no fallback                             | `api_database_url()`: the restricted role the API's transactions use |
| DATABASE_ADMIN_URL | unset                                   | Postgres connection string of the owner role |
| REDIS_URL         | KV_URL, else unset                       | Redis connection string           |
| SUPABASE_URL      | NEXT_PUBLIC_SUPABASE_URL, else unset     | Supabase project URL              |
| SUPABASE_ANON_KEY | NEXT_PUBLIC_SUPABASE_ANON_KEY, SUPABASE_PUBLISHABLE_KEY, else unset | public Supabase key |
| SUPABASE_JWT_SECRET | unset                                  | HS256 secret that verifies access tokens |
| SUPABASE_SERVICE_ROLE_KEY | unset                            | key that deletes auth users on account deletion |
| ANTHROPIC_API_KEY | unset                                    | key the assistant calls the API with |
| CHAT_MODEL        | claude-opus-5-5                          | model the assistant uses          |
| CHAT_DAILY_USD_CAP | unset                                   | USD the assistant may spend per UTC day |
| CHAT_PRICE_INPUT  | unset                                    | USD per million input tokens of CHAT_MODEL |
| CHAT_PRICE_OUTPUT | unset                                    | USD per million output tokens of CHAT_MODEL |
| GUARD_PRICE_INPUT | 0.10                                     | USD per million input tokens of the guard model |
| GUARD_PRICE_OUTPUT | 0.50                                    | USD per million output tokens of the guard model |
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date
from decimal import Decimal, InvalidOperation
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


def lenses_file() -> Path:
    return _path("LENSES_FILE", DEMO_DIR / "lenses.yaml")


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


def config_writable() -> bool:
    """Whether the API may save settings. Only an owner's own install enables it."""
    return os.environ.get("CONFIG_WRITABLE") == "1"


def _first_env(*names: str) -> str | None:
    """The first of `names` that is set to a non-empty value."""
    for name in names:
        value = os.environ.get(name)
        if value:
            return value
    return None


def database_url() -> str | None:
    return _first_env("DATABASE_URL", "POSTGRES_URL")


def api_database_url() -> str | None:
    """Connection string of the restricted `bl_api` role: DATABASE_URL and nothing else.

    POSTGRES_URL is the owner connection, which bypasses row-level security, so it is never
    a substitute: without DATABASE_URL the API has no database.
    """
    return _first_env("DATABASE_URL")


def database_admin_url() -> str | None:
    """Connection string of the owner role; only account deletion and the expiry job use it."""
    return _first_env("DATABASE_ADMIN_URL")


def cron_secret() -> str | None:
    """The bearer token the platform's scheduler sends to the job routes."""
    return _first_env("CRON_SECRET")


def redis_url() -> str | None:
    return _first_env("REDIS_URL", "KV_URL")


def supabase_url() -> str | None:
    return _first_env("SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL")


def supabase_anon_key() -> str | None:
    return _first_env("SUPABASE_ANON_KEY", "NEXT_PUBLIC_SUPABASE_ANON_KEY", "SUPABASE_PUBLISHABLE_KEY")


def supabase_jwt_secret() -> str | None:
    return _first_env("SUPABASE_JWT_SECRET")


def supabase_service_role_key() -> str | None:
    """The key of Supabase's admin API; only account deletion uses it."""
    return _first_env("SUPABASE_SERVICE_ROLE_KEY")


DEFAULT_CHAT_MODEL = "claude-opus-5-5"


def anthropic_api_key() -> str | None:
    return _first_env("ANTHROPIC_API_KEY")


def chat_model() -> str:
    return _first_env("CHAT_MODEL") or DEFAULT_CHAT_MODEL


def _positive_decimal(name: str) -> Decimal | None:
    """The variable as a finite number above zero, or None when it is unset or not one."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        return None
    return value if value.is_finite() and value > 0 else None


def chat_daily_usd_cap() -> Decimal | None:
    return _positive_decimal("CHAT_DAILY_USD_CAP")


def chat_price_input() -> Decimal | None:
    return _positive_decimal("CHAT_PRICE_INPUT")


def chat_price_output() -> Decimal | None:
    return _positive_decimal("CHAT_PRICE_OUTPUT")


# USD per million input and output tokens of the models the assistant and its guard run on.
# The server prices its requests from the environment alone; the evals use this table for any
# model other than the configured one.
MODEL_PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-5": (Decimal(2), Decimal(10)),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
}


def model_prices(model: str) -> tuple[Decimal, Decimal] | None:
    """`(input, output)` USD per million tokens of `model`, or None when it is not listed."""
    return MODEL_PRICES.get(model)


DEFAULT_GUARD_PRICE_INPUT = Decimal("0.10")
DEFAULT_GUARD_PRICE_OUTPUT = Decimal("0.50")


def guard_price_input() -> Decimal | None:
    """USD per million input tokens of the guard model; the default when unset, None when set
    to something that is not a positive number."""
    if not os.environ.get("GUARD_PRICE_INPUT", "").strip():
        return DEFAULT_GUARD_PRICE_INPUT
    return _positive_decimal("GUARD_PRICE_INPUT")


def guard_price_output() -> Decimal | None:
    """USD per million output tokens of the guard model; the default when unset, None when set
    to something that is not a positive number."""
    if not os.environ.get("GUARD_PRICE_OUTPUT", "").strip():
        return DEFAULT_GUARD_PRICE_OUTPUT
    return _positive_decimal("GUARD_PRICE_OUTPUT")


_valuation_override: ContextVar[str | None] = ContextVar("valuation_override", default=None)


@contextmanager
def valuation_as_of(day: str | date):
    """Value everything computed inside the block at `day`, whatever the environment says.

    The override lives in a context variable, so it is private to the calling thread or
    task: concurrent requests, each valuing its own book on its own date, do not see each
    other's value and the process environment is never touched.
    """
    token = _valuation_override.set(date.fromisoformat(str(day)).isoformat())
    try:
        yield
    finally:
        _valuation_override.reset(token)


def valuation_date() -> str:
    """ISO date every valuation uses.

    The date of an enclosing `valuation_as_of` block when there is one, else VALUATION_DATE
    when set. Otherwise, with LEDGER_FILE unset the engine reads the bundled
    demo, a fixed dataset that ends on DEMO_END, and values it on that date so every
    output derived from it is reproducible. With a ledger of one's own, today.
    """
    override = _valuation_override.get()
    if override:
        return override
    value = os.environ.get("VALUATION_DATE")
    if value:
        return date.fromisoformat(value).isoformat()
    if not os.environ.get("LEDGER_FILE"):
        return DEMO_END
    return date.today().isoformat()
