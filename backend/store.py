"""Books in Postgres: the journal stored relationally, behind the validation gate.

A book is one user's journal (commodities, accounts, booked transactions, prices). It
renders to beancount text and loads with the loader the CLI uses, so every view computed
from a stored book goes through the code the engine tests already cover.

Rules this module keeps:

* Transactions are stored booked: each posting carries its units, a lot posting carries the
  cost and acquisition date beancount resolved, and an amount-less posting carries the
  amount interpolation computed. Rendering is therefore deterministic.
* Rows are inserted only after beancount loads the stored book plus the draft with zero
  errors, and all rows of one draft land in a single database transaction together with
  the `books.version` bump. The book row is locked for the duration, so concurrent writers
  to one book are serialised and each validates against the book the other left.
* A draft may contain only transactions, prices and account openings, and no `option`,
  `plugin` or `include` line: those would change how the whole book loads.

Numbers in `list_transactions` are decimal strings, so no precision is lost in JSON.
"""

from __future__ import annotations

import os
import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import psycopg
import yaml
from beancount import loader
from beancount.core import data as bdata
from psycopg.types.json import Jsonb

from scripts import config, lenses, views

SEEDS = ("demo", "empty")
ALLOWED_DRAFT_ENTRIES = (bdata.Transaction, bdata.Price, bdata.Open)
_FORBIDDEN_DRAFT_LINE = re.compile(r"^\s*(option|plugin|include)\b", re.MULTILINE)
_DRAFT_SOURCE = "<string>"


class DraftRejected(Exception):
    """A draft failed validation; nothing was written. `errors` are readable messages."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class BookExists(Exception):
    """The user already has a book."""


@dataclass
class Book:
    id: uuid.UUID
    user_id: uuid.UUID
    title: str
    options: dict = field(default_factory=dict)
    lenses: dict = field(default_factory=dict)
    version: int = 1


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


# --- books ---------------------------------------------------------------------------------

_BOOK_COLUMNS = "id, user_id, title, options, lenses, version"


def _book(row) -> Book:
    return Book(id=row[0], user_id=row[1], title=row[2], options=row[3], lenses=row[4], version=row[5])


def get_book(conn: psycopg.Connection, user_id: uuid.UUID) -> Book | None:
    row = conn.execute(f"select {_BOOK_COLUMNS} from books where user_id = %s", (user_id,)).fetchone()
    return _book(row) if row else None


def demo_lenses() -> dict:
    """The contents of the bundled demo's lenses.yaml."""
    return yaml.safe_load((config.DEMO_DIR / "lenses.yaml").read_text(encoding="utf-8"))


def create_book(conn: psycopg.Connection, user_id: uuid.UUID, seed: str = "demo",
                title: str | None = None) -> Book:
    """Create the user's book, seeded with the bundled demo ledger or empty.

    Both seeds use the demo's lenses and its options (operating currencies, FIFO booking).
    Raises BookExists when the user already has a book.
    """
    if seed not in SEEDS:
        raise ValueError(f"seed must be one of {SEEDS}, got {seed!r}")
    entries: list = []
    options = {"operating_currencies": ["USD"], "booking_method": "FIFO"}
    if seed == "demo":
        from scripts import portfolio

        entries, beancount_options = portfolio.load_ledger(config.DEMO_DIR / "ledger" / "main.beancount")
        options = {
            "operating_currencies": list(beancount_options["operating_currency"]),
            "booking_method": beancount_options["booking_method"].name,
        }
    title = title or ("Demo portfolio" if seed == "demo" else "My portfolio")
    try:
        with conn.transaction():
            row = conn.execute(
                f"insert into books (user_id, title, options, lenses) values (%s, %s, %s, %s) "
                f"returning {_BOOK_COLUMNS}",
                (user_id, title, Jsonb(options), Jsonb(demo_lenses())),
            ).fetchone()
            book = _book(row)
            _insert_entries(conn, book.id, entries)
    except psycopg.errors.UniqueViolation as exc:
        raise BookExists(f"user {user_id} already has a book") from exc
    return book


def delete_book(conn: psycopg.Connection, book: Book) -> None:
    """Delete the book; its rows go with it (cascade)."""
    conn.execute("delete from books where id = %s", (book.id,))


# --- entries to rows -----------------------------------------------------------------------


def _num(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _insert_entries(conn: psycopg.Connection, book_id: uuid.UUID, entries: list) -> list[int]:
    """Insert booked entries; return the ids of the inserted transactions, in entry order.

    Must run inside a transaction. Prices upsert on (date, commodity, currency): a later
    quote for the same pair on the same day replaces the earlier one, as the latest quote
    is the one a valuation uses.
    """
    commodities, opens, closes, prices, transactions = [], [], [], [], []
    for e in entries:
        if isinstance(e, bdata.Commodity):
            commodities.append((book_id, e.currency, (e.meta or {}).get("name"), e.date))
        elif isinstance(e, bdata.Open):
            opens.append((book_id, e.account, e.date, list(e.currencies or [])))
        elif isinstance(e, bdata.Close):
            closes.append((e.date, book_id, e.account))
        elif isinstance(e, bdata.Price):
            prices.append((book_id, e.date, e.currency, _num(e.amount.number), e.amount.currency))
        elif isinstance(e, bdata.Transaction):
            transactions.append(e)

    with conn.cursor() as cur:
        cur.executemany(
            "insert into commodities (book_id, symbol, name, date) values (%s, %s, %s, %s)", commodities)
        cur.executemany(
            "insert into accounts (book_id, name, open_date, currencies) values (%s, %s, %s, %s)", opens)
        cur.executemany(
            "update accounts set close_date = %s where book_id = %s and name = %s", closes)
        cur.executemany(
            "insert into prices (book_id, date, commodity, amount, currency) values (%s, %s, %s, %s, %s) "
            "on conflict (book_id, date, commodity, currency) do update set amount = excluded.amount",
            prices)

        ids: list[int] = []
        if transactions:
            cur.executemany(
                "insert into transactions (book_id, date, flag, payee, narration, tags, links) "
                "values (%s, %s, %s, %s, %s, %s, %s) returning id",
                [(book_id, t.date, t.flag or "*", t.payee, t.narration or "",
                  sorted(t.tags or ()), sorted(t.links or ())) for t in transactions],
                returning=True,
            )
            while True:
                ids.append(cur.fetchone()[0])
                if not cur.nextset():
                    break

    if transactions:
        with conn.cursor().copy(
            "copy postings (transaction_id, position, account, units, currency, cost, cost_currency, "
            "cost_date, price, price_currency) from stdin"
        ) as copy:
            for tx_id, t in zip(ids, transactions):
                for position, p in enumerate(t.postings):
                    cost, price = p.cost, p.price
                    copy.write_row((
                        tx_id, position, p.account, _num(p.units.number), p.units.currency,
                        _num(cost.number) if cost else None,
                        cost.currency if cost else None,
                        cost.date if cost else None,
                        _num(price.number) if price else None,
                        price.currency if price else None,
                    ))
    return ids


# --- rows to beancount text ----------------------------------------------------------------


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render(conn: psycopg.Connection, book: Book) -> str:
    """The book as beancount text, ordered by date and then id, so equal rows give equal text."""
    out = [f"option \"title\" {_quote(book.title)}"]
    for currency in book.options.get("operating_currencies", []):
        out.append(f'option "operating_currency" {_quote(currency)}')
    out.append(f'option "booking_method" {_quote(book.options.get("booking_method", "FIFO"))}')
    out.append("")

    for symbol, name, d in conn.execute(
            "select symbol, name, date from commodities where book_id = %s order by date, symbol", (book.id,)):
        out.append(f"{d} commodity {symbol}")
        if name:
            out.append(f"  name: {_quote(name)}")
    out.append("")

    for name, open_date, close_date, currencies in conn.execute(
            "select name, open_date, close_date, currencies from accounts where book_id = %s "
            "order by open_date, name", (book.id,)).fetchall():
        out.append(f"{open_date} open {name} {','.join(currencies)}".rstrip())
    for name, close_date in conn.execute(
            "select name, close_date from accounts where book_id = %s and close_date is not null "
            "order by close_date, name", (book.id,)):
        out.append(f"{close_date} close {name}")
    out.append("")

    postings: dict[int, list[str]] = {}
    for tx_id, account, units, currency, cost, cost_currency, cost_date, price, price_currency in conn.execute(
            "select p.transaction_id, p.account, p.units, p.currency, p.cost, p.cost_currency, "
            "p.cost_date, p.price, p.price_currency from postings p "
            "join transactions t on t.id = p.transaction_id where t.book_id = %s "
            "order by p.transaction_id, p.position", (book.id,)):
        line = f"  {account}  {_num(units)} {currency}"
        if cost is not None:
            line += f" {{{_num(cost)} {cost_currency}, {cost_date}}}"
        if price is not None:
            line += f" @ {_num(price)} {price_currency}"
        postings.setdefault(tx_id, []).append(line)

    for tx_id, d, flag, payee, narration, tags, links in conn.execute(
            "select id, date, flag, payee, narration, tags, links from transactions where book_id = %s "
            "order by date, id", (book.id,)):
        head = f"{d} {flag}"
        if payee is not None:
            head += f" {_quote(payee)}"
        head += f" {_quote(narration)}"
        head += "".join(f" #{t}" for t in tags) + "".join(f" ^{k}" for k in links)
        out.append(head)
        out.extend(postings.get(tx_id, []))
        out.append("")

    for d, commodity, amount, currency in conn.execute(
            "select date, commodity, amount, currency from prices where book_id = %s "
            "order by date, commodity, currency", (book.id,)):
        out.append(f"{d} price {commodity} {_num(amount)} {currency}")
    return "\n".join(out) + "\n"


def _format_error(error, draft_start: int | None = None) -> str:
    source = getattr(error, "source", None)
    line = source.get("lineno") if isinstance(source, dict) else None
    if draft_start is not None and isinstance(line, int):
        if line >= draft_start:
            return f"draft line {line - draft_start + 1}: {error.message}"
        return f"stored book: {error.message}"
    return getattr(error, "message", None) or str(error)


def load(conn: psycopg.Connection, book: Book) -> tuple[list, dict]:
    """(entries, options) of the stored book; RuntimeError when the loader reports errors."""
    entries, errors, options = loader.load_string(render(conn, book))
    if errors:
        raise RuntimeError(
            f"Stored book has {len(errors)} error(s):\n" + "\n".join(_format_error(e) for e in errors))
    return entries, options


def book_data(conn: psycopg.Connection, book: Book, plan: dict, buckets: dict) -> views.Data:
    """Everything a view computes from: the book's entries, the plan, buckets and its lenses."""
    entries, options = load(conn, book)
    return views.Data(entries, options, plan, buckets, lenses.parse(book.lenses))


# --- the validation gate -------------------------------------------------------------------


def _check_draft(conn: psycopg.Connection, book: Book, text: str) -> tuple[list[str], list]:
    """(errors, booked draft entries) of the stored book with `text` appended."""
    if _FORBIDDEN_DRAFT_LINE.search(text):
        return ["a draft may not contain option, plugin or include lines"], []
    rendered = render(conn, book)
    draft_start = rendered.count("\n") + 2  # first line of the draft in the combined text
    try:
        entries, errors, _ = loader.load_string(rendered + "\n" + text)
    except Exception as exc:  # a loader crash is a rejection, never a pass
        return [f"loader raised: {exc}"], []

    in_draft = [
        e for e in entries
        if (e.meta or {}).get("filename") == _DRAFT_SOURCE and (e.meta or {}).get("lineno", 0) >= draft_start
    ]
    disallowed = [
        f"draft line {e.meta['lineno'] - draft_start + 1}: {type(e).__name__} directives are not allowed "
        f"(only transactions, prices and opens)"
        for e in in_draft if not isinstance(e, ALLOWED_DRAFT_ENTRIES)
    ]
    messages = disallowed + [_format_error(e, draft_start) for e in errors]
    if not messages and not in_draft:
        messages = ["the draft contains no transactions, prices or opens"]
    return messages, in_draft


def validate_draft(conn: psycopg.Connection, book: Book, text: str) -> list[str]:
    """Readable errors from loading the stored book plus `text`; empty when the draft is valid."""
    return _check_draft(conn, book, text)[0]


def append_draft(conn: psycopg.Connection, book: Book, text: str) -> list[int]:
    """Validate `text` and insert its booked entries; return the new transaction ids.

    Raises DraftRejected, inserting nothing, unless the stored book plus the draft loads with
    zero errors. Inserts and the version bump share one database transaction.
    """
    with conn.transaction():
        locked = conn.execute("select version from books where id = %s for update", (book.id,)).fetchone()
        if locked is None:
            raise DraftRejected(["the book no longer exists"])
        errors, entries = _check_draft(conn, book, text)
        if errors:
            raise DraftRejected(errors)
        ids = _insert_entries(conn, book.id, entries)
        book.version = conn.execute(
            "update books set version = version + 1 where id = %s returning version", (book.id,)
        ).fetchone()[0]
    return ids


# --- reading -------------------------------------------------------------------------------


def list_transactions(conn: psycopg.Connection, book: Book, limit: int = 50, before: int | None = None,
                      account_prefix: str | None = None) -> tuple[list[dict], int | None]:
    """Transactions newest id first, with their postings (numbers as decimal strings).

    `before` restricts to ids below it; `account_prefix` keeps transactions with a posting on
    an account starting with it. Returns (items, next_id): `next_id` is the id to pass as
    `before` for the following page, or None on the last page.
    """
    clauses, params = ["t.book_id = %s"], [book.id]
    if before is not None:
        clauses.append("t.id < %s")
        params.append(before)
    if account_prefix:
        clauses.append("exists (select 1 from postings p where p.transaction_id = t.id "
                       "and starts_with(p.account, %s))")
        params.append(account_prefix)
    rows = conn.execute(
        "select t.id, t.date, t.flag, t.payee, t.narration, t.tags, t.links from transactions t "
        f"where {' and '.join(clauses)} order by t.id desc limit %s", (*params, limit + 1)).fetchall()
    more = len(rows) > limit
    rows = rows[:limit]

    by_tx: dict[int, list[dict]] = {r[0]: [] for r in rows}
    if rows:
        for (tx_id, account, units, currency, cost, cost_currency, cost_date, price,
             price_currency) in conn.execute(
                "select transaction_id, account, units, currency, cost, cost_currency, cost_date, "
                "price, price_currency from postings where transaction_id = any(%s) "
                "order by transaction_id, position", ([r[0] for r in rows],)):
            by_tx[tx_id].append({
                "account": account, "units": _num(units), "currency": currency,
                "cost": _num(cost), "cost_currency": cost_currency,
                "cost_date": cost_date.isoformat() if cost_date else None,
                "price": _num(price), "price_currency": price_currency,
            })
    items = [
        {"id": i, "date": d.isoformat(), "flag": flag, "payee": payee, "narration": narration,
         "tags": list(tags), "postings": by_tx[i]}
        for i, d, flag, payee, narration, tags, _links in rows
    ]
    return items, (items[-1]["id"] if more else None)
