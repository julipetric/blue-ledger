"""Database access for the signed-in API: one transaction per request, scoped to one user.

`user_tx` connects as the restricted `bl_api` role (DATABASE_URL) and sets `app.user_id` as
the first statement of its transaction; the row-level-security policies admit only rows whose
`user_id` equals that setting. The setting is transaction-local, so it never outlives the
request that set it, and a connection is never shared between users.

`admin_tx` connects as the owner role (DATABASE_ADMIN_URL), which bypasses row-level
security. Account deletion and the expiry job are its only callers.

Every connection attempt gives up after `CONNECT_TIMEOUT_SECONDS`.

Statements are never prepared: Supabase's pooler runs in transaction mode, where a prepared
statement may be missing on the server connection a later statement is routed to.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg

from scripts import config

# A connection attempt that has not completed by then fails instead of holding the request.
CONNECT_TIMEOUT_SECONDS = 10


class Unavailable(RuntimeError):
    """The database connection this operation needs is not configured."""


# Query parameters hosting providers append for their own tooling; libpq refuses to connect
# when a URL carries a parameter it does not know.
_FOREIGN_URL_PARAMETERS = frozenset({"supa", "pgbouncer"})


def libpq_url(url: str) -> str:
    """`url` without the query parameters libpq rejects."""
    parts = urlsplit(url)
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in _FOREIGN_URL_PARAMETERS]
    return urlunsplit(parts._replace(query=urlencode(kept)))


def _connect(url: str | None, variable: str) -> psycopg.Connection:
    if not url:
        raise Unavailable(f"no database configured: set {variable}")
    return psycopg.connect(libpq_url(url), prepare_threshold=None, connect_timeout=CONNECT_TIMEOUT_SECONDS)


@contextmanager
def user_tx(user_id: uuid.UUID | str) -> Iterator[psycopg.Connection]:
    """One transaction in which row-level security shows only `user_id`'s rows.

    Commits when the block exits normally, rolls back when it raises. The connection comes
    from DATABASE_URL alone: no other variable can stand in for the restricted role.
    """
    user_id = uuid.UUID(str(user_id))
    with _connect(config.api_database_url(), "DATABASE_URL") as conn:
        conn.execute("select set_config('app.user_id', %s, true)", (str(user_id),))
        yield conn


@contextmanager
def admin_tx() -> Iterator[psycopg.Connection]:
    """One transaction as the owner role, outside row-level security."""
    with _connect(config.database_admin_url(), "DATABASE_ADMIN_URL") as conn:
        yield conn
