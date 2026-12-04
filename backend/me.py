"""The signed-in API: a user's encrypted vault under `/api/me`.

The server stores ciphertext and cannot read it: the browser encrypts the book and the
settings with a key only the user's password derives (docs/superpowers/specs/
2026-12-04-zero-knowledge-design.md). The routes store, version and return those blobs.

Every route requires a valid access token (backend/auth.py), answers 503 when the server has
no database, and is limited to RATE_LIMIT requests per user per minute (429 beyond). Each
request opens its own database connection and closes it when the response is sent; every
statement is scoped to the token's user id, so a user reaches only their own vault.

| route                  | success                                                        |
|------------------------|----------------------------------------------------------------|
| `GET /api/me`          | 200 `{user: {id, email}, vault: {kdf, wrapped_key,             |
|                        | previous_wrapped_key, book_version, book_bytes} or null}`      |
| `POST /api/me/vault`   | 201 vault body; 409 when the account already has a vault       |
| `PUT /api/me/vault`    | 200 vault body, body `{kdf, wrapped_key, expected_wrapped_key, |
|                        | previous_wrapped_key}`; 409 when the stored `wrapped_key` is   |
|                        | not `expected_wrapped_key`; 404 without a vault                |
| `DELETE /api/me/vault` | 204; removes the vault, its book and the settings ciphertext   |
| `GET /api/me/book`     | 200 `{version, ciphertext}`; 404 without a book                |
| `PUT /api/me/book`     | 200 `{version}`; 404 without a vault; 409 when `base_version`  |
|                        | is not the stored version; 413 above 4 MiB                     |
| `DELETE /api/me/book`  | 204; removes the book and the settings ciphertext              |
| `GET /api/me/settings` | 200 `{ciphertext}`, null when none is stored                   |
| `PUT /api/me/settings` | 200 `{ciphertext}`; 404 without a vault; 413 above 64 KiB      |

A vault is created once: `POST` never overwrites. A new vault starts without settings, so
`POST` first deletes any settings ciphertext left in Redis (one that an earlier vault's key
encrypted could not be decrypted); when that delete fails the answer is 503 and no vault is
created. `PUT` is a compare-and-set on the wrapped key, which makes a password change safe
against a concurrent one; `previous_wrapped_key` (string or null) is stored as given.

Tokens of anonymous Supabase users are refused on every route with 403: a vault belongs to
an account that can sign in again.

Bodies are JSON objects. A malformed body, a ciphertext that is not `v1.` + base64url, or a
KDF record of unknown keys or wrong types is 422; a body or value beyond its cap is 413. The
caps are enforced while the body is read, so an oversized request is refused without being
buffered in full.

Settings ciphertext lives in Redis (backend/kv.py). Deleting the book or the vault deletes it
too; the database change is already committed by then, so a Redis failure at that point is
logged and the request still succeeds. A Redis failure on the settings routes themselves is
503.

Errors carry fixed messages that name the field and the rule; library and database text is
logged, never returned.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Iterator

import psycopg
import redis
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend import auth, kv, vault
from scripts import config

RATE_LIMIT = 60
NOT_CONFIGURED = "accounts are not configured on this server"
NO_VAULT = "this account has no vault: create one with POST /api/me/vault"
VAULT_EXISTS = "this account already has a vault"
KEY_CHANGED = "the wrapped key changed since expected_wrapped_key: read the vault again"
ANONYMOUS = "anonymous sessions cannot use accounts: sign in with an email address"
NO_BOOK = "this account has no book"
STALE_BOOK = "the book changed since base_version: read it again"
SETTINGS_UNAVAILABLE = "the settings store is unavailable"
# Room for the JSON around a ciphertext: field names, a version number, whitespace.
ENVELOPE_BYTES = 1024

log = logging.getLogger(__name__)


# --- guards and dependencies ---------------------------------------------------------------


def guard(user: auth.User = Depends(auth.current_user)) -> auth.User:
    """The authenticated, non-anonymous user, once the server is known to have a database and
    the user is within their rate limit."""
    if user.anonymous:
        raise HTTPException(status_code=403, detail=ANONYMOUS)
    if not config.database_url():
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    if kv.hit_rate_limit(str(user.id), limit=RATE_LIMIT):
        raise HTTPException(status_code=429, detail="too many requests: limit is "
                            f"{RATE_LIMIT} per minute", headers={"Retry-After": "60"})
    return user


router = APIRouter(prefix="/api/me", dependencies=[Depends(guard)])


def connection() -> Iterator[psycopg.Connection]:
    """One database connection for the request."""
    try:
        conn = vault.connect(config.database_url())
    except psycopg.OperationalError as exc:
        raise HTTPException(status_code=503, detail="the database is unavailable") from exc
    try:
        yield conn
    finally:
        conn.close()


# --- request bodies ------------------------------------------------------------------------


async def read_object(request: Request, limit: int) -> dict:
    """The JSON object in the body, which may be at most `limit` bytes (413 beyond; 422 when
    it is not a JSON object)."""
    too_large = HTTPException(status_code=413, detail=f"the body is larger than {limit} bytes")
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise too_large
        chunks.append(chunk)
    try:
        body = json.loads(b"".join(chunks))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="the body must be a JSON object") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="the body must be a JSON object")
    return body


def rejected(error: vault.Invalid) -> HTTPException:
    return HTTPException(status_code=413 if isinstance(error, vault.TooLarge) else 422, detail=str(error))


def only(body: dict, *keys: str) -> None:
    """422 unless `body` holds exactly `keys`."""
    if set(body) != set(keys):
        raise HTTPException(status_code=422, detail=f"the body must hold exactly {', '.join(keys)}")


def _summary(found: vault.Vault) -> dict:
    return {"kdf": found.kdf, "wrapped_key": found.wrapped_key,
            "previous_wrapped_key": found.previous_wrapped_key, "book_version": found.book_version, "book_bytes": found.book_bytes}


def _forget_settings(user_id: uuid.UUID) -> None:
    """Drop the user's settings ciphertext once their book or vault is gone.

    The database commit already happened, so a settings store that is down is logged and
    the request still succeeds.
    """
    try:
        kv.delete_settings(user_id)
    except (redis.RedisError, OSError):
        log.warning("could not delete the settings of user %s", user_id, exc_info=True)


# --- account and vault ---------------------------------------------------------------------


@router.get("")
def me(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection)):
    found = vault.get_vault(conn, user.id)
    return {"user": {"id": str(user.id), "email": user.email},
            "vault": _summary(found) if found else None}


def _wrapped_key_fields(body: dict, *fields: str) -> dict:
    """The validated `kdf` and wrapped-key fields of a vault body."""
    try:
        checked = {"kdf": vault.check_kdf(body["kdf"])}
        for field in fields:
            if field == "previous_wrapped_key" and body[field] is None:
                checked[field] = None
            else:
                checked[field] = vault.check_ciphertext(body[field], field, vault.MAX_WRAPPED_KEY_BYTES)
    except vault.Invalid as error:
        raise rejected(error) from error
    return checked


@router.post("/vault")
async def post_vault(request: Request, user: auth.User = Depends(auth.current_user),
                     conn: psycopg.Connection = Depends(connection)):
    body = await read_object(request, vault.MAX_WRAPPED_KEY_BYTES + vault.MAX_KDF_BYTES + ENVELOPE_BYTES)
    only(body, "kdf", "wrapped_key")
    fields = _wrapped_key_fields(body, "wrapped_key")
    # An existing vault keeps its settings: only a vault about to be created clears them.
    if await run_in_threadpool(vault.get_vault, conn, user.id) is not None:
        raise HTTPException(status_code=409, detail=VAULT_EXISTS)
    try:
        await run_in_threadpool(kv.delete_settings, user.id)
    except (redis.RedisError, OSError) as exc:
        log.error("settings of user %s could not be cleared", user.id, exc_info=True)
        raise HTTPException(status_code=503, detail=SETTINGS_UNAVAILABLE) from exc
    try:
        created = await run_in_threadpool(vault.create_vault, conn, user.id, fields["kdf"], fields["wrapped_key"])
    except vault.NoVault as exc:
        log.warning("vault of user %s refused: no account row", user.id)
        raise HTTPException(status_code=404, detail="this account does not exist") from exc
    if created is None:
        raise HTTPException(status_code=409, detail=VAULT_EXISTS)
    return JSONResponse(_summary(created), status_code=201)


@router.put("/vault")
async def put_vault(request: Request, user: auth.User = Depends(auth.current_user),
                    conn: psycopg.Connection = Depends(connection)):
    body = await read_object(request, 3 * vault.MAX_WRAPPED_KEY_BYTES + vault.MAX_KDF_BYTES + ENVELOPE_BYTES)
    only(body, "kdf", "wrapped_key", "expected_wrapped_key", "previous_wrapped_key")
    fields = _wrapped_key_fields(body, "wrapped_key", "expected_wrapped_key", "previous_wrapped_key")
    try:
        found = await run_in_threadpool(
            vault.rewrap_vault, conn, user.id, fields["kdf"], fields["wrapped_key"],
            fields["expected_wrapped_key"], fields["previous_wrapped_key"])
    except vault.WrappedKeyConflict as exc:
        raise HTTPException(status_code=409, detail=KEY_CHANGED) from exc
    except vault.NoVault as exc:
        raise HTTPException(status_code=404, detail=NO_VAULT) from exc
    return _summary(found)


@router.delete("/vault", status_code=204)
def delete_vault(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection)):
    vault.delete_vault(conn, user.id)
    _forget_settings(user.id)
    return Response(status_code=204)


# --- the book ------------------------------------------------------------------------------


@router.get("/book")
def get_book(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection)):
    stored = vault.get_book(conn, user.id)
    if stored is None:
        raise HTTPException(status_code=404, detail=NO_BOOK)
    return {"version": stored[0], "ciphertext": stored[1]}


@router.put("/book")
async def put_book(request: Request, user: auth.User = Depends(auth.current_user),
                   conn: psycopg.Connection = Depends(connection)):
    body = await read_object(request, vault.MAX_BOOK_BYTES + ENVELOPE_BYTES)
    only(body, "ciphertext", "base_version")
    try:
        ciphertext = vault.check_ciphertext(body["ciphertext"], "ciphertext", vault.MAX_BOOK_BYTES)
        base_version = vault.check_base_version(body["base_version"])
    except vault.Invalid as error:
        raise rejected(error) from error
    try:
        version = await run_in_threadpool(vault.put_book, conn, user.id, ciphertext, base_version)
    except vault.VersionConflict as exc:
        raise HTTPException(status_code=409, detail=STALE_BOOK) from exc
    except vault.NoVault as exc:
        raise HTTPException(status_code=404, detail=NO_VAULT) from exc
    return {"version": version}


@router.delete("/book", status_code=204)
def delete_book(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection)):
    vault.delete_book(conn, user.id)
    _forget_settings(user.id)
    return Response(status_code=204)


# --- settings ------------------------------------------------------------------------------


@router.get("/settings")
def get_settings(user: auth.User = Depends(auth.current_user)):
    try:
        return {"ciphertext": kv.get_settings(user.id)}
    except (redis.RedisError, OSError) as exc:
        log.error("settings of user %s could not be read", user.id, exc_info=True)
        raise HTTPException(status_code=503, detail=SETTINGS_UNAVAILABLE) from exc


@router.put("/settings")
async def put_settings(request: Request, user: auth.User = Depends(auth.current_user),
                       conn: psycopg.Connection = Depends(connection)):
    body = await read_object(request, vault.MAX_SETTINGS_BYTES + ENVELOPE_BYTES)
    only(body, "ciphertext")
    try:
        ciphertext = vault.check_ciphertext(body["ciphertext"], "ciphertext", vault.MAX_SETTINGS_BYTES)
    except vault.Invalid as error:
        raise rejected(error) from error
    # Settings belong to a vault: without one the key could never decrypt them.
    if await run_in_threadpool(vault.get_vault, conn, user.id) is None:
        raise HTTPException(status_code=404, detail=NO_VAULT)
    try:
        await run_in_threadpool(kv.put_settings, user.id, ciphertext)
    except (redis.RedisError, OSError) as exc:
        log.error("settings of user %s could not be stored", user.id, exc_info=True)
        raise HTTPException(status_code=503, detail=SETTINGS_UNAVAILABLE) from exc
    return {"ciphertext": ciphertext}
