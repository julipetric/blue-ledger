"""Encrypted vaults in Postgres: the server's side of zero-knowledge storage.

A vault is one user's row: the KDF parameters, the user key wrapped by a key only the
user's password derives, and the book's ciphertext. Nothing here can read the book or the
key. The module checks only what the server can check without reading: ciphertexts are
well formed (`v1.` + base64url) and within size, and the KDF record is a small object of
known keys.

Rules this module keeps:

* A write to the book names the version it was based on (`base_version`) and is a single
  `UPDATE ... WHERE book_version = base_version`, so two writers with the same base cannot
  both win: the second finds the version already moved and gets `VersionConflict`.
* Every change to the book, deleting it included, increments `book_version`. A writer
  holding a version from before a delete or a newer write is therefore always refused. A
  vault without a book keeps its version; the next writer bases on that version (0 for a
  new vault).
* A vault is created once (`create_vault` never overwrites) and its wrapped key changes only
  by compare-and-set against the key the caller last saw (`rewrap_vault`); the previous
  wrapped key is kept beside it so a re-wrap can be rolled back by the client.
* The vault row is the account's anchor: the book and its version live in it, and deleting
  the vault deletes them.
* Validation errors (`Invalid`) carry fixed messages that name the field and the rule, never
  the submitted value.

Connections are autocommit and never prepare statements.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
from psycopg.types.json import Jsonb

from scripts import config

MAX_BOOK_BYTES = 4 * 1024 * 1024
MAX_SETTINGS_BYTES = 64 * 1024
MAX_WRAPPED_KEY_BYTES = 1024
MAX_KDF_BYTES = 1024
MAX_VERSION = 2**63 - 1

_CIPHERTEXT = re.compile(r"v1\.[A-Za-z0-9_-]+")
_KDF_STRING_KEYS = {"alg": 32}
_KDF_INT_KEYS = ("m", "t", "p", "v")
_KDF_INT_MAX = 2**31 - 1


class Invalid(ValueError):
    """A submitted value breaks a rule; `str(error)` is safe to show the client."""


class TooLarge(Invalid):
    """A submitted value exceeds its size cap."""


class VersionConflict(Exception):
    """The book's stored version is not the version the write was based on."""


class NoVault(Exception):
    """The user has no vault (or no account row for one)."""


class WrappedKeyConflict(Exception):
    """The vault's stored wrapped key is not the one the re-wrap expected."""


@dataclass(frozen=True)
class Vault:
    user_id: uuid.UUID
    kdf: dict
    wrapped_key: str
    previous_wrapped_key: str | None
    book_version: int
    book_bytes: int


def database_url() -> str | None:
    """The configured database URL: `config.database_url()` when defined, else the environment."""
    getter = getattr(config, "database_url", None)
    url = getter() if callable(getter) else None
    return url or os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")


# Query parameters hosting providers append for their own tooling; libpq refuses to connect
# when a URL carries a parameter it does not know.
_FOREIGN_URL_PARAMETERS = frozenset({"supa", "pgbouncer"})


def libpq_url(url: str) -> str:
    """`url` without the query parameters libpq rejects."""
    parts = urlsplit(url)
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if k not in _FOREIGN_URL_PARAMETERS]
    return urlunsplit(parts._replace(query=urlencode(kept)))


def connect(url: str | None = None) -> psycopg.Connection:
    """A connection in autocommit mode; writes group their statements in `conn.transaction()`.

    Statements are never prepared: Supabase's pooler runs in transaction mode, where a
    prepared statement may be missing on the server connection the next statement gets.
    """
    url = url or database_url()
    if not url:
        raise RuntimeError("no database configured: set DATABASE_URL (or POSTGRES_URL)")
    return psycopg.connect(libpq_url(url), autocommit=True, prepare_threshold=None)


# --- validation ----------------------------------------------------------------------------


def check_ciphertext(value, field: str, max_bytes: int) -> str:
    """`value` when it is a `v1.` + base64url string of at most `max_bytes` characters."""
    if not isinstance(value, str):
        raise Invalid(f"{field} must be a string")
    if len(value) > max_bytes:
        raise TooLarge(f"{field} is larger than {max_bytes} bytes")
    if not _CIPHERTEXT.fullmatch(value):
        raise Invalid(f"{field} must be 'v1.' followed by base64url characters")
    return value


def check_kdf(value) -> dict:
    """`value` when it is an object holding exactly the KDF keys with the right types,
    within MAX_KDF_BYTES once serialised."""
    if not isinstance(value, dict):
        raise Invalid("kdf must be an object")
    if any(k not in (*_KDF_STRING_KEYS, *_KDF_INT_KEYS) for k in value):
        raise Invalid("kdf has keys other than alg, m, t, p and v")
    missing = [k for k in (*_KDF_STRING_KEYS, *_KDF_INT_KEYS) if k not in value]
    if missing:
        raise Invalid(f"kdf lacks {', '.join(missing)}")
    for key, limit in _KDF_STRING_KEYS.items():
        item = value[key]
        if not isinstance(item, str) or not item or len(item) > limit:
            raise Invalid(f"kdf.{key} must be a non-empty string of at most {limit} characters")
    for key in _KDF_INT_KEYS:
        item = value[key]
        if type(item) is not int or not 0 < item <= _KDF_INT_MAX:
            raise Invalid(f"kdf.{key} must be a positive integer")
    if len(json.dumps(value, separators=(",", ":")).encode()) > MAX_KDF_BYTES:
        raise TooLarge(f"kdf is larger than {MAX_KDF_BYTES} bytes")
    return value


def check_base_version(value) -> int:
    if type(value) is not int or not 0 <= value <= MAX_VERSION:
        raise Invalid("base_version must be a non-negative integer")
    return value


# --- vaults --------------------------------------------------------------------------------

_COLUMNS = "user_id, kdf, wrapped_key, previous_wrapped_key, book_version, book_bytes"


def _vault(row) -> Vault:
    return Vault(user_id=row[0], kdf=row[1], wrapped_key=row[2],
                 previous_wrapped_key=row[3], book_version=row[4], book_bytes=row[5])


def get_vault(conn: psycopg.Connection, user_id: uuid.UUID) -> Vault | None:
    row = conn.execute(f"select {_COLUMNS} from vaults where user_id = %s", (user_id,)).fetchone()
    return _vault(row) if row else None


def create_vault(conn: psycopg.Connection, user_id: uuid.UUID, kdf: dict, wrapped_key: str) -> Vault | None:
    """Create the user's vault; None when one already exists (it is left untouched).

    Raises `NoVault` when `user_id` has no account row.
    """
    try:
        row = conn.execute(
            f"insert into vaults (user_id, kdf, wrapped_key) values (%s, %s, %s) "
            f"on conflict (user_id) do nothing returning {_COLUMNS}",
            (user_id, Jsonb(kdf), wrapped_key)).fetchone()
    except psycopg.errors.ForeignKeyViolation as exc:
        raise NoVault() from exc
    return _vault(row) if row else None


def rewrap_vault(conn: psycopg.Connection, user_id: uuid.UUID, kdf: dict, wrapped_key: str,
                 expected_wrapped_key: str, previous_wrapped_key: str | None) -> Vault:
    """Replace the KDF record and wrapped key when the stored wrapped key is `expected_wrapped_key`.

    `previous_wrapped_key` is stored as given (None clears it). The book is untouched. The
    check and the write are one statement, so of two re-wraps expecting the same key only one
    applies. Raises `WrappedKeyConflict` when the stored key differs and `NoVault` when there
    is no vault.
    """
    row = conn.execute(
        f"update vaults set kdf = %s, wrapped_key = %s, previous_wrapped_key = %s "
        f"where user_id = %s and wrapped_key = %s returning {_COLUMNS}",
        (Jsonb(kdf), wrapped_key, previous_wrapped_key, user_id, expected_wrapped_key)).fetchone()
    if row:
        return _vault(row)
    if conn.execute("select 1 from vaults where user_id = %s", (user_id,)).fetchone():
        raise WrappedKeyConflict()
    raise NoVault()


def delete_vault(conn: psycopg.Connection, user_id: uuid.UUID) -> None:
    conn.execute("delete from vaults where user_id = %s", (user_id,))


# --- the book ------------------------------------------------------------------------------


def get_book(conn: psycopg.Connection, user_id: uuid.UUID) -> tuple[int, str] | None:
    """(version, ciphertext), or None when the user has no vault or the vault has no book."""
    row = conn.execute("select book_version, book from vaults where user_id = %s and book is not null",
                       (user_id,)).fetchone()
    return (row[0], row[1]) if row else None


def put_book(conn: psycopg.Connection, user_id: uuid.UUID, ciphertext: str, base_version: int) -> int:
    """Store `ciphertext` as the book when the stored version is `base_version`; the new version.

    Raises `VersionConflict` when the stored version differs and `NoVault` when there is no
    vault.
    """
    row = conn.execute(
        "update vaults set book = %s, book_bytes = %s, book_version = book_version + 1 "
        "where user_id = %s and book_version = %s returning book_version",
        (ciphertext, len(ciphertext), user_id, base_version)).fetchone()
    if row:
        return row[0]
    if conn.execute("select 1 from vaults where user_id = %s", (user_id,)).fetchone():
        raise VersionConflict()
    raise NoVault()


def delete_book(conn: psycopg.Connection, user_id: uuid.UUID) -> None:
    """Remove the book's ciphertext and move its version, so no earlier writer can write.

    Does nothing when there is no vault or no book.
    """
    conn.execute(
        "update vaults set book = null, book_bytes = 0, book_version = book_version + 1 "
        "where user_id = %s and book is not null", (user_id,))
