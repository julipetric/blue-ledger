"""The signed-in API: a user's book, settings, preferences and activity under `/api/me`.

The server keeps each user's journal, settings and conversations encrypted at rest
(backend/store.py) and decrypts them per request to compute views and to validate entries.
Every route runs in one database transaction scoped to the token's user id
(backend/db.py), so a user reaches only their own rows.

Every route requires a valid access token (backend/auth.py), answers 503 when the server has
no database, and is limited to RATE_LIMIT requests per user per minute (429 beyond). A user
with a verified second factor (`public.has_verified_factor`) is served only on a token whose
`aal` is `aal2`: a token obtained with the password alone is answered 401 "Enter the code
from your authenticator app." When that cannot be looked up the answer is 503. Tokens
of anonymous Supabase users are accepted: such a user is a sandbox, a throwaway account
holding the demo book (see below). Every route except `DELETE /api/me` records that the
account was used just now.

| route                              | success                                                  |
|------------------------------------|----------------------------------------------------------|
| `GET /api/me`                      | 200 `{user: {id, email, sandbox}, book: {version, kind}  |
|                                    | or null, preferences}`                                   |
| `POST /api/me/book`                | 201 `{version, kind}`, body `{kind}` (`demo` or `empty`); |
|                                    | 409 when a book exists                                   |
| `DELETE /api/me/book`              | 204; removes the book, the settings, the conversations   |
|                                    | and the proposals                                        |
| `GET /api/me/views`                | 200 every view of the book, computed with its settings   |
| `GET /api/me/transactions`         | 200 `{items, next}`; query `limit`, `before`, `account`  |
| `POST /api/me/drafts/check`        | 200 `{errors, entry, summary}`, body `{draft}`; nothing  |
|                                    | is written                                               |
| `POST /api/me/drafts`              | 201 `{version}`, body `{draft, base_version}`; 422       |
|                                    | `{detail: errors}` when the draft is refused; 409 when   |
|                                    | the book is not at `base_version`                        |
| `GET /api/me/settings`             | 200 `{settings, choices}`                                |
| `PUT /api/me/settings`             | 200 `{settings, choices}`, body a settings document      |
| `PUT /api/me/preferences`          | 200 the preferences, body any of `{assistant_enabled,    |
|                                    | retention, consent_version}`                             |
| `GET /api/me/activity`             | 200 `{items, next}`, newest first, 50 per page; query    |
|                                    | `before`                                                 |
| `GET /api/me/export`               | 200 JSON attachment with the book, settings, preferences, conversations and activity |
| `DELETE /api/me`                   | 204, body `{confirm: "DELETE"}`                          |

Routes that need a book answer 404 for an account without one: a signed-in account is given
none until `POST /api/me/book`. Turning the assistant on requires `consent_version` to be
`CONSENT_VERSION` (backend/agent/categories.py): 422 when it is missing, 409 when it is an
older text.

Journal writes go through the validation gate (`scripts.vault.check_draft` / `append`) and a
compare-and-set on the book version (`Store.save_journal`), so two writers of the same
version cannot both win.

Sandboxes: a sandbox without a book is given the demo book on its first request, and a
sandbox creating a book itself is counted the same way. Creations are limited to
SANDBOXES_PER_DAY per client address per UTC day (429 beyond). The count lives in Redis; when
Redis cannot be reached the creation is refused with 503.

Account deletion removes the user's rows through the privileged connection, then the user's
Redis keys, then the user in Supabase Auth (`delete_auth_user`). It needs the privileged
connection and the Supabase admin key to be configured and refuses with 503 before touching
anything otherwise. The rows go first: when the Redis or the Auth step fails the answer is
503 and the data is already gone, and repeating the request finishes the job. A token of a deleted
account is answered 401 and recreates nothing.

Activity records name categories of what happened, never values ("Recorded an entry").

Bodies are JSON objects; a malformed body or an unexpected field is 422 and a body beyond its
cap is 413. The caps are enforced while the body is read, so an oversized request is refused
without being buffered in full. Errors carry fixed messages that name the field and the
rule; submitted values, library text and database text are never returned (the readable
errors of a refused draft or settings document are the engine's own).
"""

from __future__ import annotations

import json
import logging
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Iterator

import httpx
import psycopg
import redis
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from backend import auth, db, kv
from backend.agent.categories import CONSENT_VERSION
from backend.compute import client_address
from backend.store import Exists, Preferences, Store, VersionConflict
from scripts import config, vault

RATE_LIMIT = 60
SANDBOXES_PER_DAY = 5
ACTIVITY_PAGE = 50
# Activity ids are bigint columns: a larger `before` could never match one.
MAX_ACTIVITY_ID = 2**63 - 1
RETENTIONS = ("none", "30d", "forever")
AUTH_TIMEOUT_SECONDS = 5
MAX_DRAFT_BODY_BYTES = 64 * 1024
MAX_SETTINGS_BODY_BYTES = 64 * 1024
MAX_SMALL_BODY_BYTES = 1024
MAX_ACCOUNT_FILTER = 200

NOT_CONFIGURED = "accounts are not configured on this server"
DATABASE_UNAVAILABLE = "the database is unavailable"
ACCOUNT_GONE = "this account no longer exists"
SECOND_FACTOR = "Enter the code from your authenticator app."
NO_BOOK = "this account has no book: create one with POST /api/me/book"
BOOK_EXISTS = "this account already has a book"
STALE_BOOK = "the book changed since base_version: read it again"
BOOK_UNREADABLE = "the book could not be computed"
SANDBOX_UNAVAILABLE = "sandboxes cannot be created right now"
STALE_CONSENT = "the consent text changed: read it and confirm again"
DELETION_NOT_CONFIGURED = "account deletion is not configured on this server"
DELETION_INCOMPLETE = "the data is deleted but the sign-in could not be removed: repeat the request"
KEYS_INCOMPLETE = "the data is deleted but its cached keys could not be removed: repeat the request"
ERASURE_FAILURES = {"rows": DATABASE_UNAVAILABLE, "keys": KEYS_INCOMPLETE, "auth": DELETION_INCOMPLETE}

# What the activity record says for each kind of event: categories, never values.
DESCRIPTIONS = {
    "book_created": "Created a book",
    "book_deleted": "Deleted the book",
    "entry_recorded": "Recorded an entry",
    "settings_changed": "Changed settings",
    "assistant_on": "Turned the assistant on",
    "assistant_off": "Turned the assistant off",
    "assistant_consent": "Accepted the updated assistant terms",
    "retention_changed": "Changed chat retention",
    "export": "Exported data",
}

# Every table that holds rows of a user, children before parents.
USER_TABLES = ("proposals", "conversations", "settings", "books", "preferences", "activity")

log = logging.getLogger(__name__)


# --- guards and dependencies ---------------------------------------------------------------


def guard(user: auth.User = Depends(auth.current_user)) -> auth.User:
    """The authenticated user, once the server is known to have a database, the user is within
    their rate limit and has entered their second factor if they enrolled one."""
    if not config.api_database_url():
        raise HTTPException(status_code=503, detail=NOT_CONFIGURED)
    if kv.hit_rate_limit(str(user.id), limit=RATE_LIMIT):
        raise HTTPException(status_code=429, detail="too many requests: limit is "
                            f"{RATE_LIMIT} per minute", headers={"Retry-After": "60"})
    if user.aal != "aal2" and not user.anonymous and has_verified_factor(user):
        raise HTTPException(status_code=401, detail=SECOND_FACTOR, headers={"WWW-Authenticate": "Bearer"})
    return user


def has_verified_factor(user: auth.User) -> bool:
    """Whether the user enrolled and confirmed a second factor. A lookup that fails for any
    database reason (no connection, a missing function, a missing privilege) is 503, so a token
    without the second factor is never served for want of an answer."""
    try:
        with db.user_tx(user.id) as conn:
            row = conn.execute("select public.has_verified_factor(%s)", (user.id,)).fetchone()
    except (db.Unavailable, psycopg.Error) as exc:
        log.error("the second factor of a user could not be looked up: %s", exc)
        raise HTTPException(status_code=503, detail=DATABASE_UNAVAILABLE) from exc
    return bool(row and row[0])


router = APIRouter(prefix="/api/me")


@contextmanager
def account(user: auth.User) -> Iterator[Store]:
    """The user's `Store` inside one transaction that commits when the block ends normally
    and rolls back when it raises.

    The account is marked as used on entry; a sandbox is marked as one. A database that
    cannot be reached is 503, and a token of an account that no longer exists is 401: the
    rows of a deleted account are never recreated.
    """
    try:
        with db.user_tx(user.id) as conn:
            store = Store(conn, user.id)
            store.touch()
            if user.anonymous:
                store.put_preferences(sandbox=True)
            yield store
    except psycopg.errors.ForeignKeyViolation as exc:
        raise HTTPException(status_code=401, detail=ACCOUNT_GONE,
                            headers={"WWW-Authenticate": "Bearer"}) from exc
    except (db.Unavailable, psycopg.OperationalError) as exc:
        log.error("the database is unavailable: %s", exc)
        raise HTTPException(status_code=503, detail=DATABASE_UNAVAILABLE) from exc


# --- request bodies and parameters ---------------------------------------------------------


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
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail="the body must be a JSON object") from exc
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="the body must be a JSON object")
    return body


def only(body: dict, *required: str, optional: tuple[str, ...] = ()) -> None:
    """422 unless `body` holds every field of `required` and no field beyond `required` and
    `optional`."""
    if not set(required) <= set(body) <= set(required) | set(optional):
        fields = [*required, *(f"{name} (optional)" for name in optional)]
        raise HTTPException(status_code=422, detail=f"the body must hold exactly: {', '.join(fields)}")


def whole_number(value, name: str) -> int:
    """`value` when it is a JSON integer (a boolean is not one); 422 otherwise."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise HTTPException(status_code=422, detail=f"{name} must be an integer")
    return value


def query_number(request: Request, name: str, default: int | None, low: int, high: int | None = None) -> int | None:
    """The integer query parameter `name`, `default` when absent; 422 outside `low`..`high`."""
    raw = request.query_params.get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or value < low or (high is not None and value > high):
        bound = f" from {low} to {high}" if high is not None else f" of at least {low}"
        raise HTTPException(status_code=422, detail=f"{name} must be an integer{bound}")
    return value


def reject_unknown_query(request: Request, *allowed: str) -> None:
    if set(request.query_params) - set(allowed):
        raise HTTPException(status_code=422, detail=f"the query accepts only {', '.join(allowed) or 'no parameters'}")


# --- shared steps --------------------------------------------------------------------------


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def preferences_body(prefs: Preferences) -> dict:
    return {
        "assistant_enabled": prefs.assistant_enabled, "retention": prefs.retention,
        "consent_version": prefs.consent_version, "consented_at": _iso(prefs.consented_at),
        "sandbox": prefs.sandbox, "last_used_at": _iso(prefs.last_used_at),
    }


def book_summary(book) -> dict | None:
    return {"version": book.version, "kind": book.kind} if book is not None else None


def require_book(store: Store):
    book = store.book()
    if book is None:
        raise HTTPException(status_code=404, detail=NO_BOOK)
    return book


def reserve_sandbox(request: Request) -> None:
    """Count a sandbox creation against the client address: 429 beyond SANDBOXES_PER_DAY a
    day, 503 when the count cannot be kept."""
    try:
        created = kv.sandbox_creations(client_address(request))
    except kv.Unavailable as exc:
        log.error("sandbox creations cannot be counted: %s", exc)
        raise HTTPException(status_code=503, detail=SANDBOX_UNAVAILABLE) from exc
    if created > SANDBOXES_PER_DAY:
        now = datetime.now(timezone.utc)
        midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        raise HTTPException(
            status_code=429, headers={"Retry-After": str(int((midnight - now).total_seconds()) + 1)},
            detail=f"too many sandboxes from this address: limit is {SANDBOXES_PER_DAY} per day")


def computed(user_id, call, *args):
    """`call(*args)` with the engine's failures on a stored book reported as one fixed 500.

    The log line names the exception type and the user, never the exception text: engine
    messages can quote the book's narrations."""
    try:
        return call(*args)
    except (RuntimeError, ValueError) as exc:
        log.error("a stored book could not be computed (%s) for user %s", type(exc).__name__, user_id)
        raise HTTPException(status_code=500, detail=BOOK_UNREADABLE) from exc


# --- account and book ----------------------------------------------------------------------


@router.get("")
def me(request: Request, user: auth.User = Depends(guard)):
    with account(user) as store:
        book = store.book()
        if book is None and user.anonymous:
            reserve_sandbox(request)
            try:
                book = store.create_book("demo")
            except Exists:
                book = store.book()
        prefs = store.preferences()
    return {
        "user": {"id": str(user.id), "email": user.email, "sandbox": user.anonymous or prefs.sandbox},
        "book": book_summary(book),
        "preferences": preferences_body(prefs),
    }


@router.post("/book")
async def post_book(request: Request, user: auth.User = Depends(guard)):
    body = await read_object(request, MAX_SMALL_BODY_BYTES)
    only(body, "kind")
    kind = body["kind"]
    if not isinstance(kind, str) or kind not in vault.SEEDS:
        raise HTTPException(status_code=422, detail=f"kind must be one of {', '.join(vault.SEEDS)}")

    def work():
        with account(user) as store:
            if store.book() is not None:
                raise HTTPException(status_code=409, detail=BOOK_EXISTS)
            if user.anonymous:
                reserve_sandbox(request)
            try:
                book = store.create_book(kind)
            except Exists as exc:
                raise HTTPException(status_code=409, detail=BOOK_EXISTS) from exc
            store.log("book_created", DESCRIPTIONS["book_created"])
        return JSONResponse({"version": book.version, "kind": book.kind}, status_code=201)

    return await run_in_threadpool(work)


@router.delete("/book", status_code=204)
def delete_book(user: auth.User = Depends(guard)):
    with account(user) as store:
        if store.book() is not None:
            store.delete_book()
            store.log("book_deleted", DESCRIPTIONS["book_deleted"])
    return Response(status_code=204)


# --- views and transactions ----------------------------------------------------------------


@router.get("/views")
def get_views(request: Request, user: auth.User = Depends(guard)):
    reject_unknown_query(request)
    with account(user) as store:
        book = require_book(store)
        return computed(user.id, vault.views, book.journal, store.settings())


@router.get("/transactions")
def get_transactions(request: Request, user: auth.User = Depends(guard)):
    reject_unknown_query(request, "limit", "before", "account")
    limit = query_number(request, "limit", 50, 1, vault.MAX_PAGE)
    before = query_number(request, "before", None, 1)
    filter_account = request.query_params.get("account")
    if filter_account is not None and len(filter_account) > MAX_ACCOUNT_FILTER:
        raise HTTPException(status_code=422, detail=f"account must be at most {MAX_ACCOUNT_FILTER} characters")
    with account(user) as store:
        book = require_book(store)
        return computed(user.id, lambda: vault.transactions(book.journal, limit, before, filter_account or None))


# --- drafts --------------------------------------------------------------------------------


def draft_text(body: dict) -> str:
    draft = body["draft"]
    if not isinstance(draft, str):
        raise HTTPException(status_code=422, detail="draft must be text")
    return draft


@router.post("/drafts/check")
async def check_draft(request: Request, user: auth.User = Depends(guard)):
    body = await read_object(request, MAX_DRAFT_BODY_BYTES)
    only(body, "draft")
    draft = draft_text(body)

    def work():
        with account(user) as store:
            book = require_book(store)
            checked = computed(user.id, vault.preview, book.journal, draft)
        if checked["errors"]:
            return {"errors": checked["errors"], "entry": "", "summary": None}
        try:
            summary = vault.describe(checked["entry"])
        except vault.DraftRejected as rejected:
            return {"errors": rejected.errors, "entry": "", "summary": None}
        return {"errors": [], "entry": checked["entry"], "summary": summary}

    return await run_in_threadpool(work)


@router.post("/drafts")
async def post_draft(request: Request, user: auth.User = Depends(guard)):
    body = await read_object(request, MAX_DRAFT_BODY_BYTES)
    only(body, "draft", "base_version")
    draft = draft_text(body)
    base_version = whole_number(body["base_version"], "base_version")

    def work():
        with account(user) as store:
            book = require_book(store)
            if book.version != base_version:
                raise HTTPException(status_code=409, detail=STALE_BOOK)
            try:
                journal = vault.append(book.journal, draft)
            except vault.DraftRejected as rejected:
                raise HTTPException(status_code=422, detail=rejected.errors) from rejected
            except vault.BookError as exc:
                log.error("a stored book could not be loaded (%s) for user %s", type(exc).__name__, user.id)
                raise HTTPException(status_code=500, detail=BOOK_UNREADABLE) from exc
            try:
                version = store.save_journal(journal, base_version)
            except VersionConflict as exc:
                raise HTTPException(status_code=409, detail=STALE_BOOK) from exc
            store.log("entry_recorded", DESCRIPTIONS["entry_recorded"])
        return JSONResponse({"version": version}, status_code=201)

    return await run_in_threadpool(work)


# --- settings and preferences --------------------------------------------------------------


@router.get("/settings")
def get_settings(request: Request, user: auth.User = Depends(guard)):
    reject_unknown_query(request)
    with account(user) as store:
        book = require_book(store)
        return computed(user.id, vault.settings, book.journal, store.settings())


@router.put("/settings")
async def put_settings(request: Request, user: auth.User = Depends(guard)):
    document = await read_object(request, MAX_SETTINGS_BODY_BYTES)

    def work():
        with account(user) as store:
            book = require_book(store)
            try:
                normalized = vault.validate_settings(book.journal, document)
            except vault.SettingsError as rejected:
                raise HTTPException(status_code=422, detail=rejected.errors) from rejected
            store.put_settings(normalized)
            store.log("settings_changed", DESCRIPTIONS["settings_changed"])
            return computed(user.id, vault.settings, book.journal, normalized)

    return await run_in_threadpool(work)


@router.put("/preferences")
async def put_preferences(request: Request, user: auth.User = Depends(guard)):
    body = await read_object(request, MAX_SMALL_BODY_BYTES)
    only(body, optional=("assistant_enabled", "retention", "consent_version"))
    if not body:
        raise HTTPException(status_code=422, detail="the body must hold at least one preference")
    changes: dict = {}
    enabled = body.get("assistant_enabled")
    if "assistant_enabled" in body:
        if not isinstance(enabled, bool):
            raise HTTPException(status_code=422, detail="assistant_enabled must be true or false")
        changes["assistant_enabled"] = enabled
    if "retention" in body:
        if body["retention"] not in RETENTIONS:
            raise HTTPException(status_code=422, detail=f"retention must be one of {', '.join(RETENTIONS)}")
        changes["retention"] = body["retention"]
    if "consent_version" in body:
        if enabled is not True:
            raise HTTPException(status_code=422, detail="consent_version applies only when turning the assistant on")
        if whole_number(body["consent_version"], "consent_version") != CONSENT_VERSION:
            raise HTTPException(status_code=409, detail=STALE_CONSENT)
    elif enabled is True:
        raise HTTPException(status_code=422, detail="consent_version is required to turn the assistant on")

    def work():
        with account(user) as store:
            before = store.preferences()
            if enabled is True:
                changes["consent_version"] = CONSENT_VERSION
                changes["consented_at"] = datetime.now(timezone.utc)
            after = store.put_preferences(**changes)
            if after.assistant_enabled != before.assistant_enabled:
                kind = "assistant_on" if after.assistant_enabled else "assistant_off"
                store.log(kind, DESCRIPTIONS[kind])
            elif enabled is True and after.consent_version != before.consent_version:
                store.log("assistant_consent", DESCRIPTIONS["assistant_consent"])
            if after.retention != before.retention:
                store.log("retention_changed", DESCRIPTIONS["retention_changed"])
        return preferences_body(after)

    return await run_in_threadpool(work)


# --- activity and export -------------------------------------------------------------------


@router.get("/activity")
def get_activity(request: Request, user: auth.User = Depends(guard)):
    reject_unknown_query(request, "before")
    before = query_number(request, "before", None, 1, MAX_ACTIVITY_ID)
    with account(user) as store:
        rows = store.activity(limit=ACTIVITY_PAGE + 1, before=before)
    items = rows[:ACTIVITY_PAGE]
    return {"items": items, "next": items[-1]["id"] if len(rows) > ACTIVITY_PAGE else None}


@router.get("/export")
def export(request: Request, user: auth.User = Depends(guard)):
    reject_unknown_query(request)
    with account(user) as store:
        everything = store.export()
        store.log("export", DESCRIPTIONS["export"])
    return Response(
        content=json.dumps(everything, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="blue-ledger-export.json"'},
    )


# --- deleting the account ------------------------------------------------------------------


class AuthDeletionFailed(Exception):
    """Supabase Auth did not delete the user."""


def delete_auth_user(user_id: uuid.UUID) -> None:
    """Delete the user in Supabase Auth through its admin API; a user that is already gone
    counts as deleted. Raises `AuthDeletionFailed` otherwise."""
    base, key = config.supabase_url(), config.supabase_service_role_key()
    if not base or not key:
        raise AuthDeletionFailed("the Supabase admin API is not configured")
    try:
        response = httpx.delete(
            f"{base.rstrip('/')}/auth/v1/admin/users/{user_id}",
            headers={"apikey": key, "Authorization": f"Bearer {key}"},
            timeout=AUTH_TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        raise AuthDeletionFailed(type(exc).__name__) from exc
    if response.status_code != 404 and not response.is_success:
        raise AuthDeletionFailed(f"status {response.status_code}")


def delete_rows(user_id: uuid.UUID, *, keep_preferences: bool = False) -> None:
    with db.admin_tx() as conn:
        for table in USER_TABLES:
            if keep_preferences and table == "preferences":
                continue
            conn.execute(f"delete from {table} where user_id = %s", (user_id,))


class ErasureFailed(Exception):
    """A step of `erase_account` did not complete; `step` is `rows`, `keys` or `auth`."""

    def __init__(self, step: str):
        super().__init__(f"the {step} of the account could not be deleted")
        self.step = step


def erase_account(user_id: uuid.UUID, *, keep_preferences: bool = False) -> None:
    """Delete a user's rows, then the user's Redis keys, then the user in Supabase Auth.

    The order is what makes a repeated call finish an interrupted one: the rows go first, so
    nothing of the user's data outlives a failure of the later steps, and a step that finds
    nothing left to delete succeeds. Raises `ErasureFailed` naming the
    step that failed, with the underlying error as its cause.

    With `keep_preferences` the `preferences` row stays until the Auth user is deleted (the
    foreign key cascades it). Callers that find their work by that row, such as the expiry
    job, can then find an interrupted erasure again.
    """
    try:
        delete_rows(user_id, keep_preferences=keep_preferences)
    except (db.Unavailable, psycopg.OperationalError) as exc:
        raise ErasureFailed("rows") from exc
    try:
        kv.delete_user_keys(user_id)
    except (redis.RedisError, OSError) as exc:
        raise ErasureFailed("keys") from exc
    try:
        delete_auth_user(user_id)
    except AuthDeletionFailed as exc:
        raise ErasureFailed("auth") from exc


@router.delete("", status_code=204)
async def delete_account(request: Request, user: auth.User = Depends(guard)):
    body = await read_object(request, MAX_SMALL_BODY_BYTES)
    only(body, "confirm")
    if body["confirm"] != "DELETE":
        raise HTTPException(status_code=422, detail='confirm must be "DELETE"')
    if not (config.database_admin_url() and config.supabase_url() and config.supabase_service_role_key()):
        raise HTTPException(status_code=503, detail=DELETION_NOT_CONFIGURED)

    def work():
        try:
            erase_account(user.id)
        except ErasureFailed as exc:
            log.error("the account of user %s could not be erased", user.id, exc_info=True)
            raise HTTPException(status_code=503, detail=ERASURE_FAILURES[exc.step]) from exc

    await run_in_threadpool(work)
    return Response(status_code=204)
