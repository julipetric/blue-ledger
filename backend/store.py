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
  `plugin`, `include`, `pushtag`, `poptag`, `pushmeta` or `popmeta` line: those would change
  how the whole book loads.
* Rendering writes a stored value into beancount text only when it fits the token it is
  written as: accounts match beancount's account grammar, currencies its currency grammar,
  tags and links its tag grammar, and text fields hold no line break or control character.
  The same checks run on a draft's entries, so a book the gate accepts always renders.
  `load` also refuses text with a directive the store does not emit (`include`, `plugin`,
  tag and metadata pushes, or more `option` lines than the book's options produce), so a
  stored value cannot make the loader read a file or run code.
* Loader failures are reported to callers as `StoredBookError`, whose message is fixed;
  the loader's own text stays in `StoredBookError.detail` for logging.

Numbers in `list_transactions` are decimal strings, so no precision is lost in JSON.
"""

from __future__ import annotations

import logging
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

from scripts import config, lenses, portfolio, views

log = logging.getLogger(__name__)

SEEDS = ("demo", "empty")
# Per-book caps, checked when a draft is appended: they bound what one account can store.
MAX_TRANSACTIONS = 5_000
MAX_ACCOUNTS = 1_000
MAX_COMMODITIES = 1_000
MAX_PRICES = 100_000
ALLOWED_DRAFT_ENTRIES = (bdata.Transaction, bdata.Price, bdata.Open)
_FORBIDDEN_DRAFT_LINE = re.compile(
    r"^\s*(option|plugin|include|pushtag|poptag|pushmeta|popmeta)\b", re.MULTILINE)
_FORBIDDEN_DRAFT_MESSAGE = (
    "a draft may not contain option, plugin, include, pushtag, poptag, pushmeta or popmeta lines")
# Directives the loader acts on outside the entries: `render` never emits these, and emits
# `option` only in its header.
_FOREIGN_DIRECTIVE = re.compile(r"^\s*(include|plugin|pushtag|poptag|pushmeta|popmeta)\b", re.MULTILINE)
_OPTION_DIRECTIVE = re.compile(r"^\s*option\b", re.MULTILINE)
_DRAFT_SOURCE = "<string>"
BOOKING_METHODS = ("STRICT", "STRICT_WITH_SIZE", "FIFO", "LIFO", "HIFO", "AVERAGE", "NONE")

STORED_BOOK_MESSAGE = "the stored book could not be loaded"

# Beancount's lexer accepts any non-ASCII character inside account names.
_NON_ASCII = r"[^\x00-\x7f\s]"
_ACCOUNT = re.compile(
    rf"(?:[A-Z]|{_NON_ASCII})(?:[A-Za-z0-9-]|{_NON_ASCII})*"
    rf"(?::(?:[A-Z0-9]|{_NON_ASCII})(?:[A-Za-z0-9-]|{_NON_ASCII})*)+")
_CURRENCY = re.compile(r"/?[A-Z](?:[A-Z0-9'._-]{0,22}[A-Z0-9])?")
_TAG = re.compile(r"[A-Za-z0-9_/.-]+")
_FLAG = re.compile(r"[*!&#?%A-Z]")
_CONTROL = re.compile(r"[\x00-\x08\x0a-\x1f\x7f]")


class DraftRejected(Exception):
    """A draft failed validation; nothing was written. `errors` are readable messages."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = errors


class StoredBookError(RuntimeError):
    """The stored book cannot be rendered or loaded.

    `str(error)` is a fixed message that is safe to show a client; `detail` carries the
    specifics (loader messages, the offending value) for logs only.
    """

    def __init__(self, detail: str):
        super().__init__(STORED_BOOK_MESSAGE)
        self.detail = detail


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


def _token(pattern: re.Pattern, kind: str):
    def check(value) -> str:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            raise StoredBookError(f"{kind} {value!r} is not valid beancount")
        return value
    return check


_account = _token(_ACCOUNT, "account")
_currency = _token(_CURRENCY, "currency")
_tag = _token(_TAG, "tag or link")
_flag = _token(_FLAG, "flag")


def _text(value: str) -> str:
    """`value` when it holds no line break or control character."""
    if _CONTROL.search(value):
        raise StoredBookError(f"text {value!r} contains a line break or control character")
    return value


def _quote(text: str) -> str:
    return '"' + _text(text).replace("\\", "\\\\").replace('"', '\\"') + '"'


def _option_lines(book: Book) -> list[str]:
    method = book.options.get("booking_method", "FIFO")
    if method not in BOOKING_METHODS:
        raise StoredBookError(f"booking method {method!r} is not one of {BOOKING_METHODS}")
    lines = [f'option "title" {_quote(book.title)}']
    lines += [f'option "operating_currency" {_quote(_currency(c))}'
              for c in book.options.get("operating_currencies", [])]
    lines.append(f'option "booking_method" {_quote(method)}')
    return lines


def render(conn: psycopg.Connection, book: Book) -> str:
    """The book as beancount text, ordered by date and then id, so equal rows give equal text."""
    out = _option_lines(book)
    out.append("")

    for symbol, name, d in conn.execute(
            "select symbol, name, date from commodities where book_id = %s order by date, symbol", (book.id,)):
        out.append(f"{d} commodity {_currency(symbol)}")
        if name:
            out.append(f"  name: {_quote(name)}")
    out.append("")

    for name, open_date, close_date, currencies in conn.execute(
            "select name, open_date, close_date, currencies from accounts where book_id = %s "
            "order by open_date, name", (book.id,)).fetchall():
        out.append(f"{open_date} open {_account(name)} {','.join(_currency(c) for c in currencies)}".rstrip())
    for name, close_date in conn.execute(
            "select name, close_date from accounts where book_id = %s and close_date is not null "
            "order by close_date, name", (book.id,)):
        out.append(f"{close_date} close {_account(name)}")
    out.append("")

    postings: dict[int, list[str]] = {}
    for tx_id, account, units, currency, cost, cost_currency, cost_date, price, price_currency in conn.execute(
            "select p.transaction_id, p.account, p.units, p.currency, p.cost, p.cost_currency, "
            "p.cost_date, p.price, p.price_currency from postings p "
            "join transactions t on t.id = p.transaction_id where t.book_id = %s "
            "order by p.transaction_id, p.position", (book.id,)):
        line = f"  {_account(account)}  {_num(units)} {_currency(currency)}"
        if cost is not None:
            line += f" {{{_num(cost)} {_currency(cost_currency)}, {cost_date}}}"
        if price is not None:
            line += f" @ {_num(price)} {_currency(price_currency)}"
        postings.setdefault(tx_id, []).append(line)

    for tx_id, d, flag, payee, narration, tags, links in conn.execute(
            "select id, date, flag, payee, narration, tags, links from transactions where book_id = %s "
            "order by date, id", (book.id,)):
        head = f"{d} {_flag(flag)}"
        if payee is not None:
            head += f" {_quote(payee)}"
        head += f" {_quote(narration)}"
        head += "".join(f" #{_tag(t)}" for t in tags) + "".join(f" ^{_tag(k)}" for k in links)
        out.append(head)
        out.extend(postings.get(tx_id, []))
        out.append("")

    for d, commodity, amount, currency in conn.execute(
            "select date, commodity, amount, currency from prices where book_id = %s "
            "order by date, commodity, currency", (book.id,)):
        out.append(f"{d} price {_currency(commodity)} {_num(amount)} {_currency(currency)}")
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
    """(entries, options) of the stored book.

    Raises StoredBookError when the text holds a directive the store does not emit or when
    the loader reports errors.
    """
    text = render(conn, book)
    if _FOREIGN_DIRECTIVE.search(text) or len(_OPTION_DIRECTIVE.findall(text)) > len(_option_lines(book)):
        raise StoredBookError("the rendered book contains a directive the store does not emit")
    entries, errors, options = loader.load_string(text)
    if errors:
        raise StoredBookError(
            f"stored book has {len(errors)} error(s):\n" + "\n".join(_format_error(e) for e in errors))
    return entries, options


def book_data(conn: psycopg.Connection, book: Book, plan: dict, buckets: dict) -> views.Data:
    """Everything a view computes from: the book's entries, the plan, buckets and its lenses."""
    entries, options = load(conn, book)
    return views.Data(entries, options, plan, buckets, lenses.parse(book.lenses))


# --- the validation gate -------------------------------------------------------------------


def _entry_problems(entry) -> list[str]:
    """Why `entry` could not be written into beancount text, one message per offending value."""
    checks: list[tuple] = []
    if isinstance(entry, bdata.Transaction):
        checks += [(_flag, entry.flag or "*")]
        checks += [(_text, v) for v in (entry.payee, entry.narration or "") if v is not None]
        checks += [(_tag, t) for t in (*(entry.tags or ()), *(entry.links or ()))]
        for p in entry.postings:
            checks += [(_account, p.account), (_currency, p.units.currency)]
            if p.cost is not None:
                checks.append((_currency, p.cost.currency))
            if p.price is not None:
                checks.append((_currency, p.price.currency))
    elif isinstance(entry, bdata.Open):
        checks += [(_account, entry.account)] + [(_currency, c) for c in entry.currencies or ()]
    elif isinstance(entry, bdata.Price):
        checks += [(_currency, entry.currency), (_currency, entry.amount.currency)]
    problems = []
    for check, value in checks:
        try:
            check(value)
        except StoredBookError as exc:
            problems.append(exc.detail)
    return problems


def _limit_problems(entries: list) -> list[str]:
    """Messages for each per-book cap the combined entries exceed."""
    transactions = accounts = prices = 0
    commodities: set[str] = set()
    for e in entries:
        if isinstance(e, bdata.Transaction):
            transactions += 1
            commodities.update(p.units.currency for p in e.postings)
        elif isinstance(e, bdata.Open):
            accounts += 1
        elif isinstance(e, bdata.Price):
            prices += 1
            commodities.update((e.currency, e.amount.currency))
        elif isinstance(e, bdata.Commodity):
            commodities.add(e.currency)
    found = []
    for name, count, cap in (("transactions", transactions, MAX_TRANSACTIONS),
                             ("accounts", accounts, MAX_ACCOUNTS),
                             ("commodities", len(commodities), MAX_COMMODITIES),
                             ("prices", prices, MAX_PRICES)):
        if count > cap:
            found.append(f"a book holds at most {cap} {name}; this draft would bring it to {count}")
    return found


def _unvalued_problems(entries: list, options: dict, book: Book) -> list[str]:
    """Messages for each commodity the book holds that has no price path to its planning lens.

    A view values every held commodity in the planning lens at the book's latest date, so a
    commodity without a `price` directive linking it to that lens (directly or through
    another commodity) makes every view fail. The cost a lot was bought at is not a price.
    """
    lens = lenses.parse(book.lenses).planning
    dates = [e.date for e in entries if isinstance(e, (bdata.Transaction, bdata.Price))]
    as_of = max(dates).isoformat() if dates else config.valuation_date()
    try:
        portfolio.query_account_values(entries, options, lens, as_of)
        portfolio.query_liabilities(entries, options, lens, as_of)
    except RuntimeError as exc:
        named = re.search(rf"no price path to {re.escape(lens)} for (.+?) \(", str(exc))
        names = named.group(1) if named else "a commodity"
        return [f"no price for {names}: the book cannot be valued in {lens}. Add a price "
                f"directive in the same draft, for example `{as_of} price {names.split(',')[0]} 10 {lens}`"]
    return []


def _check_draft(conn: psycopg.Connection, book: Book, text: str) -> tuple[list[str], list]:
    """(errors, booked draft entries) of the stored book with `text` appended."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if _FORBIDDEN_DRAFT_LINE.search(text):
        return [_FORBIDDEN_DRAFT_MESSAGE], []
    rendered = render(conn, book)
    draft_start = rendered.count("\n") + 2  # first line of the draft in the combined text
    try:
        entries, errors, options = loader.load_string(rendered + "\n" + text)
    except Exception:  # a loader crash is a rejection, never a pass
        log.exception("the loader raised on a draft")
        return ["the draft could not be parsed"], []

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
    if not messages:
        for e in in_draft:
            messages += [f"draft line {e.meta['lineno'] - draft_start + 1}: {problem}"
                         for problem in _entry_problems(e)]
    if not messages:
        messages = _limit_problems(entries) or _unvalued_problems(entries, options, book)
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
