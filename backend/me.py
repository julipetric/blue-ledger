"""The signed-in API: a user's book, settings, views and transactions under `/api/me`.

Every route requires a valid access token (backend/auth.py), answers 503 when the server has
no database, and is limited to RATE_LIMIT requests per user per minute (429 beyond). Each
request opens its own database connection and closes it when the response is sent; the
statements are scoped by the caller's book, which is looked up from the token's user id.

Settings. A user's settings document lives in Redis (backend/kv.py). A user who has not
saved one gets the default document of their book:

* a book that has every account the demo plan and buckets reference (a book seeded from the
  demo) gets the demo's document, so goals, rules, targets and buckets are meaningful out
  of the box;
* any other book gets no goals, rules, targets or buckets, because those would name
  accounts the book does not have. It shows only its planning lens and measures against the
  uninvested-cash benchmark: the other lenses and the inflation benchmark need rate and
  price-index quotes, which a book without prices does not have, and a view that needs a
  missing quote cannot be computed.

Valuation date. A stored book values itself at the date of its latest price (else its latest
transaction, else today). The engine reads the date from `config.valuation_date()`, and the
request sets it for its own computation with `config.valuation_as_of`, which is private to
the running thread: neither the process environment nor another request's valuation is
affected.

Errors. A failure inside the server (the stored book does not load, a view cannot be
computed, the settings store is down after a write) is logged with its detail and answered
with a fixed message: loader and library text can carry file contents or hosts. Only errors
about the caller's own input (a draft's validation errors, an invalid settings document)
are returned as written.

Views. `GET /api/me/views` is cached in Redis under the book version and the hash of the
settings document, so a write to the book (which bumps the version) or to the settings
never serves a stale body.
"""

from __future__ import annotations

import copy
import logging
import uuid
from datetime import date
from functools import lru_cache
from typing import Iterator, Literal

import psycopg
import redis
import yaml
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from backend import auth, kv, store
from backend.compute import MAX_BODY_BYTES, _read_document, engine_id
from scripts import config, lenses, settings, views

RATE_LIMIT = 60
NOT_CONFIGURED = "accounts are not configured on this server"
NO_BOOK = "this account has no book: create one with POST /api/me/book"
MAX_PAGE = 200
VIEWS_FAILED = "the views could not be computed"

log = logging.getLogger(__name__)


# --- guards and dependencies ---------------------------------------------------------------


def guard(user: auth.User = Depends(auth.current_user)) -> auth.User:
    """The authenticated user, once the server is known to have a database and the user is
    within their rate limit."""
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
        conn = store.connect(config.database_url())
    except psycopg.OperationalError as exc:
        raise HTTPException(status_code=503, detail="the database is unavailable") from exc
    try:
        yield conn
    finally:
        conn.close()


def user_book(user: auth.User = Depends(auth.current_user),
              conn: psycopg.Connection = Depends(connection)) -> store.Book:
    book = store.get_book(conn, user.id)
    if book is None:
        raise HTTPException(status_code=404, detail=NO_BOOK)
    return book


# --- settings documents --------------------------------------------------------------------


@lru_cache(maxsize=1)
def _demo_plan_and_buckets() -> tuple[dict, dict]:
    read = lambda name: yaml.safe_load((config.DEMO_DIR / name).read_text(encoding="utf-8"))  # noqa: E731
    return read("plan.yaml"), read("buckets.yaml")


def _demo_accounts(plan: dict, buckets: dict) -> set[str]:
    """Every account the demo's goals and buckets name."""
    named = {a for goal in plan.get("goals") or [] for a in goal.get("accounts") or []}
    for bucket in (buckets.get("buckets") or {}).values():
        named.update(bucket.get("accounts") or [])
    return named


def _book_accounts(conn: psycopg.Connection, book: store.Book) -> list[str]:
    return [r[0] for r in conn.execute("select name from accounts where book_id = %s order by name",
                                       (book.id,))]


def _base(accounts: list[str]) -> tuple[dict, dict]:
    """The plan and buckets a book's documents are applied to: the demo's when the book has the
    accounts they name, empty otherwise."""
    plan, buckets = _demo_plan_and_buckets()
    if _demo_accounts(plan, buckets) <= set(accounts):
        return copy.deepcopy(plan), copy.deepcopy(buckets)
    return {}, {}


def _choices(book: store.Book, accounts: list[str]) -> dict:
    """What a document may reference: the book's lenses and benchmarks and its asset accounts."""
    body = settings.choices([], lenses.parse(book.lenses))
    body["accounts"] = [a for a in accounts if a.startswith("Assets:")]
    return body


def _document(user_id: uuid.UUID, book: store.Book, accounts: list[str]) -> dict:
    """The user's stored settings document, else the default document of their book."""
    stored = kv.get_settings(user_id)
    if stored is not None:
        return stored
    plan, buckets = _base(accounts)
    cfg = lenses.parse(book.lenses)
    if plan:
        return settings.current_document(plan, buckets, cfg)
    cash = next((b.id for b in cfg.benchmarks if b.kind == "cash"), None)
    return settings.current_document({"lenses": [cfg.planning], "benchmark": cash}, buckets, cfg)


def _valuation_date(conn: psycopg.Connection, book: store.Book) -> str:
    row = conn.execute(
        "select coalesce((select max(date) from prices where book_id = %(b)s), "
        "(select max(date) from transactions where book_id = %(b)s))", {"b": book.id}).fetchone()
    return (row[0] or date.today()).isoformat()


def _summary(book: store.Book) -> dict:
    return {"id": str(book.id), "title": book.title, "version": book.version}


def _rejected(error: settings.SettingsError) -> HTTPException:
    return HTTPException(status_code=422, detail=error.errors)


def _forget_settings(user_id: uuid.UUID) -> None:
    """Drop the user's settings document once their book has changed.

    The database commit already happened, so a settings store that is down is logged and
    the request still succeeds.
    """
    try:
        kv.delete_settings(user_id)
    except (redis.RedisError, OSError):
        log.warning("could not delete the settings of user %s", user_id, exc_info=True)


# --- account and book ----------------------------------------------------------------------


@router.get("")
def me(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection)):
    book = store.get_book(conn, user.id)
    return {
        "user": {"id": str(user.id), "email": user.email, "anonymous": user.anonymous},
        "book": _summary(book) if book else None,
    }


class NewBook(BaseModel):
    seed: Literal["demo", "empty"]


@router.post("/book", status_code=201)
def create_book(body: NewBook, user: auth.User = Depends(auth.current_user),
                conn: psycopg.Connection = Depends(connection)):
    try:
        book = store.create_book(conn, user.id, seed=body.seed)
    except store.BookExists as exc:
        raise HTTPException(status_code=409, detail="this account already has a book") from exc
    _forget_settings(user.id)
    return _summary(book)


@router.delete("/book", status_code=204)
def delete_book(user: auth.User = Depends(auth.current_user),
                conn: psycopg.Connection = Depends(connection)):
    book = store.get_book(conn, user.id)
    if book is not None:
        store.delete_book(conn, book)
    _forget_settings(user.id)
    return Response(status_code=204)


# --- views and settings --------------------------------------------------------------------


@router.get("/views")
def book_views(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection),
               book: store.Book = Depends(user_book)):
    accounts = _book_accounts(conn, book)
    document = _document(user.id, book, accounts)
    # The key covers everything a body depends on: the book's version, the settings and the
    # engine that computed it, so a deployment never serves bodies another engine produced.
    doc_hash = kv.settings_hash({"settings": document, "engine": engine_id()})
    cached = kv.get_cached_views(user.id, book.version, doc_hash)
    if cached is not None:
        return {"version": book.version, "views": cached}

    plan, buckets = _base(accounts)
    try:
        data = store.book_data(conn, book, plan, buckets)
        with config.valuation_as_of(_valuation_date(conn, book)):
            computed = settings.compute_views(data, document)
    except settings.SettingsError as error:
        raise _rejected(error) from error
    except store.StoredBookError as exc:
        log.error("stored book of user %s did not load: %s", user.id, exc.detail)
        raise HTTPException(status_code=500, detail=store.STORED_BOOK_MESSAGE) from exc
    except RuntimeError as exc:
        log.error("views of user %s could not be computed: %s", user.id, exc)
        raise HTTPException(status_code=500, detail=VIEWS_FAILED) from exc
    body = jsonable_encoder(computed)
    kv.put_cached_views(user.id, book.version, doc_hash, body)
    return {"version": book.version, "views": body}


@router.get("/settings")
def get_settings(user: auth.User = Depends(auth.current_user), conn: psycopg.Connection = Depends(connection),
                 book: store.Book = Depends(user_book)):
    accounts = _book_accounts(conn, book)
    return {"settings": _document(user.id, book, accounts), "choices": _choices(book, accounts)}


@router.put("/settings")
async def put_settings(request: Request, user: auth.User = Depends(auth.current_user),
                       conn: psycopg.Connection = Depends(connection),
                       book: store.Book = Depends(user_book)):
    document = await _read_document(request)

    def run():
        accounts = _book_accounts(conn, book)
        choices = _choices(book, accounts)
        normalized = settings.validate_document(document, lenses.parse(book.lenses), choices["accounts"])
        kv.put_settings(user.id, normalized)
        return {"settings": normalized, "choices": choices}

    try:
        return await run_in_threadpool(run)
    except settings.SettingsError as error:
        raise _rejected(error) from error


# --- transactions --------------------------------------------------------------------------


@router.get("/transactions")
def transactions(limit: int = Query(50, ge=1, le=MAX_PAGE), before: int | None = Query(None, ge=1),
                 account: str | None = Query(None, max_length=200),
                 conn: psycopg.Connection = Depends(connection), book: store.Book = Depends(user_book)):
    items, next_id = store.list_transactions(conn, book, limit=limit, before=before, account_prefix=account)
    return {"items": items, "next": next_id}


def _failure(status: int, errors: list[str]) -> JSONResponse:
    return JSONResponse(status_code=status, content={"ok": False, "errors": errors})


def _stored_book_failure(user_id: uuid.UUID, exc: store.StoredBookError) -> JSONResponse:
    log.error("stored book of user %s did not render: %s", user_id, exc.detail)
    return _failure(500, [store.STORED_BOOK_MESSAGE])


async def _draft_text(request: Request) -> tuple[str | None, JSONResponse | None]:
    """(text, None) for a body `{"text": str}` of at most MAX_BODY_BYTES, else (None, the response)."""
    try:
        body = await _read_document(request)
    except HTTPException as exc:
        return None, _failure(exc.status_code, exc.detail if isinstance(exc.detail, list) else [str(exc.detail)])
    if not isinstance(body, dict) or not isinstance(body.get("text"), str):
        return None, _failure(422, ['the body must be a JSON object {"text": "<beancount draft>"}'])
    return body["text"], None


@router.post("/transactions/preview")
async def preview_transactions(request: Request, user: auth.User = Depends(auth.current_user),
                               conn: psycopg.Connection = Depends(connection),
                               book: store.Book = Depends(user_book)):
    text, failure = await _draft_text(request)
    if failure:
        return failure
    try:
        errors = await run_in_threadpool(store.validate_draft, conn, book, text)
    except store.StoredBookError as exc:
        return _stored_book_failure(user.id, exc)
    return {"ok": not errors, "errors": errors}


@router.post("/transactions", status_code=201)
async def append_transactions(request: Request, user: auth.User = Depends(auth.current_user),
                              conn: psycopg.Connection = Depends(connection),
                              book: store.Book = Depends(user_book)):
    text, failure = await _draft_text(request)
    if failure:
        return failure
    try:
        ids = await run_in_threadpool(store.append_draft, conn, book, text)
    except store.DraftRejected as rejected:
        return _failure(422, rejected.errors)
    except store.StoredBookError as exc:
        return _stored_book_failure(user.id, exc)
    return {"ok": True, "ids": ids, "version": book.version}
