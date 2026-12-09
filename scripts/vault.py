"""The engine of a zero-knowledge book: pure functions over one beancount text.

A book is a single beancount text (options, commodities, opens, booked transactions, prices;
no `include`, no `plugin`). Nothing here reads a database, the network or a ledger file: the
browser runs these functions in Pyodide on the text it decrypted, and the server tests run
them natively. Only the bundled demo (`demo/`, found relative to the package) is read, for
the demo seed and for the lenses, plan and buckets every book is measured against.

Rules this module keeps:

* A book's text is booked: each lot posting carries its cost and acquisition date and each
  amount-less posting the amount interpolation computed, so the text loads identically
  wherever it is read. `append` writes a draft's entries in that booked form.
* A book's text may contain only `option` lines for its title, operating currencies and
  booking method, and no `include`, `plugin`, `pushtag`, `poptag`, `pushmeta` or `popmeta`
  line: those would make the loader read files, run code or change how the rest loads.
  The check parses the text with `beancount.parser.parser.parse_string`, which neither
  imports plugins nor follows includes, and refuses it when the parse records a plugin, an
  include or an option outside the allowed ones, wherever on the line the keyword stands.
  Only text that passes is handed to `loader.load_string`.
* A draft may contain only transactions, prices and account openings, and none of those
  directives either. It is accepted only when the book plus the draft loads with zero errors,
  every text field is a single line, every held commodity has a price path to the planning
  lens (the cost a lot was bought at is not a price) and the per-book caps hold.
* A book is valued at the date of its latest price, else its latest transaction, else today.
  The valuation date is passed to the engine through `config.valuation_as_of`, never through
  the environment.

`call` is the single entry point the browser uses: it names one of the functions below and
passes its arguments as a JSON object. Results are encoded as the API encodes bodies
(`dumps`): a `Decimal` without a fractional part is an integer, any other a float, and dates
are ISO strings.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime
import enum
import json
import re
from collections import deque
from datetime import date
from decimal import Decimal
from functools import lru_cache

import yaml
from beancount import loader
from beancount.core import data as bdata
from beancount.core.amount import Amount
from beancount.core.number import MISSING
from beancount.parser import parser, printer

from scripts import bql as engine_bql
from scripts import config, lenses
from scripts import portfolio
from scripts import settings as engine_settings
from scripts import views as engine_views

SettingsError = engine_settings.SettingsError

SEEDS = ("demo", "empty")
# Per-book caps, checked when a draft is appended: they bound what one account can store.
MAX_TRANSACTIONS = 5_000
MAX_ACCOUNTS = 1_000
MAX_COMMODITIES = 1_000
MAX_PRICES = 100_000
MAX_PAGE = 200
MAX_QUERY_ROWS = 200
ALLOWED_DRAFT_ENTRIES = (bdata.Transaction, bdata.Price, bdata.Open)
# `option` names a book's text may carry.
BOOK_OPTIONS = ("title", "operating_currency", "booking_method")

_FORBIDDEN_DRAFT_LINE = re.compile(
    r"^\s*(option|plugin|include|pushtag|poptag|pushmeta|popmeta)\b", re.MULTILINE)
_FORBIDDEN_DRAFT_MESSAGE = (
    "a draft may not contain option, plugin, include, pushtag, poptag, pushmeta or popmeta lines")
# Directives the loader acts on outside the entries; a book's text never holds them.
_FOREIGN_DIRECTIVE = re.compile(r"^\s*(include|plugin|pushtag|poptag|pushmeta|popmeta)\b", re.MULTILINE)
_OPTION_NAME = re.compile(r'^\s*option\s+"([^"\n]*)"', re.MULTILINE)
_OPTION_LINE = re.compile(r"^\s*option\b", re.MULTILINE)
_DRAFT_SOURCE = "<string>"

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
        self.errors = list(errors)


class BookError(ValueError):
    """A book's text cannot be loaded: it holds a directive it may not, or the loader reports errors."""


# --- encoding ------------------------------------------------------------------------------


def _encode(value):
    """`value` as plain JSON types, the way the API encodes a response body."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    if isinstance(value, Decimal):
        exponent = value.as_tuple().exponent
        return int(value) if isinstance(exponent, int) and exponent >= 0 else float(value)
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    if isinstance(value, enum.Enum):
        return _encode(value.value)
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _encode(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {_key(k): _encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset, deque)):
        return [_encode(v) for v in value]
    raise TypeError(f"{type(value).__name__} is not JSON serialisable")


def _key(key):
    encoded = _encode(key)
    return encoded if isinstance(encoded, (str, int, float, bool)) or encoded is None else str(encoded)


def dumps(value) -> str:
    """`value` as JSON text. NaN and infinity are refused: they are not JSON."""
    return json.dumps(_encode(value), allow_nan=False, separators=(",", ":"))


# --- seeds ---------------------------------------------------------------------------------


def _quote(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _header(title: str, operating_currencies, booking_method: str) -> str:
    lines = [f"option \"title\" {_quote(title)}"]
    lines += [f"option \"operating_currency\" {_quote(c)}" for c in operating_currencies]
    lines.append(f"option \"booking_method\" {_quote(booking_method)}")
    return "\n".join(lines) + "\n"


def _print(entries) -> str:
    """Entries as beancount text, separated by blank lines."""
    return "\n".join(printer.format_entry(e) for e in entries)


@lru_cache(maxsize=1)
def _demo_lenses_data() -> dict:
    return yaml.safe_load((config.DEMO_DIR / "lenses.yaml").read_text(encoding="utf-8"))


def _cfg() -> lenses.LensConfig:
    return lenses.parse(_demo_lenses_data())


def seed(kind: str) -> str:
    """The text of a new book: the bundled demo flattened into one file, or an empty book.

    Both carry the booking method the engine's gate assumes (FIFO). The empty book's
    operating currencies are the currencies the demo's lenses are quoted in.
    """
    if kind not in SEEDS:
        raise ValueError(f"seed must be one of {SEEDS}, got {kind!r}")
    if kind == "empty":
        currencies = [l.id for l in _cfg().lenses if l.kind in ("base", "rate")]
        return _header("My portfolio", currencies, "FIFO")
    entries, options = portfolio.load_ledger(config.DEMO_DIR / "ledger" / "main.beancount")
    kept = [e for e in entries
            if isinstance(e, (bdata.Commodity, bdata.Open, bdata.Close, bdata.Price, bdata.Transaction))]
    header = _header(options["title"], options["operating_currency"], options["booking_method"].name)
    return header + "\n" + _print(kept)


# --- reading a book ------------------------------------------------------------------------


def _normalize(text: str) -> str:
    """`text` with `\\n` line ends and, when it is not empty, a final line end."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text if not text or text.endswith("\n") else text + "\n"


_DEFAULT_OPTIONS = parser.parse_string("")[2]
# Entries of the parsed options map that the parser accumulates from the text; `option`
# lines do not set them.
_DERIVED_OPTIONS = ("dcontext",)


def _parse_problem(text: str) -> str | None:
    """Why `text` may not be handed to the loader, judged on what the parser records; or None.

    The parser reports `plugin` and `include` directives and `option` settings wherever they
    stand in a line, including after another statement on the same line, where line-anchored
    patterns do not see them. Syntax errors are left to the loader to report: they carry the
    line numbers, and the loader reads nothing for a directive that did not parse.
    """
    try:
        _, _, options = parser.parse_string(text)
    except Exception:  # a parser crash is a rejection, never a pass
        return "the book could not be parsed"
    if options["plugin"] or options["include"]:
        return "the book contains an include or plugin directive"
    changed = [k for k, v in options.items() if k not in BOOK_OPTIONS + _DERIVED_OPTIONS and v != _DEFAULT_OPTIONS.get(k)]
    if changed:
        return f"the book may only set the options {', '.join(BOOK_OPTIONS)}"
    return None


def _journal_problem(journal: str) -> str | None:
    """Why `journal` may not be loaded, or None."""
    if _FOREIGN_DIRECTIVE.search(journal):
        return "the book contains an include, plugin, pushtag, poptag, pushmeta or popmeta directive"
    options = _OPTION_NAME.findall(journal)
    if len(options) != len(_OPTION_LINE.findall(journal)) or any(o not in BOOK_OPTIONS for o in options):
        return f"the book may only set the options {', '.join(BOOK_OPTIONS)}"
    return _parse_problem(journal)


def _format_error(error, draft_start: int | None = None) -> str:
    source = getattr(error, "source", None)
    line = source.get("lineno") if isinstance(source, dict) else None
    if draft_start is not None and isinstance(line, int):
        if line >= draft_start:
            return f"draft line {line - draft_start + 1}: {error.message}"
        return f"book line {line}: {error.message}"
    return getattr(error, "message", None) or str(error)


@lru_cache(maxsize=2)
def _load(journal: str) -> tuple[list, dict]:
    """(entries, options) of `journal`. The result is shared between calls: do not modify it."""
    journal = _normalize(journal)
    problem = _journal_problem(journal)
    if problem:
        raise BookError(problem)
    entries, errors, options = loader.load_string(journal)
    if errors:
        raise BookError(f"the book has {len(errors)} error(s):\n" + "\n".join(_format_error(e) for e in errors))
    return entries, options


def _accounts(entries) -> list[str]:
    return sorted({e.account for e in entries if isinstance(e, bdata.Open)})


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


def _base(accounts: list[str]) -> tuple[dict, dict]:
    """The plan and buckets a book's settings document is applied to: the demo's when the book
    has every account they name, empty otherwise (they would name accounts the book lacks)."""
    plan, buckets = _demo_plan_and_buckets()
    if _demo_accounts(plan, buckets) <= set(accounts):
        return copy.deepcopy(plan), copy.deepcopy(buckets)
    return {}, {}


def _default_document(accounts: list[str]) -> dict:
    """The settings of a book that has none: the demo's when the book carries the demo's
    accounts, otherwise only the planning lens measured against the uninvested-cash benchmark
    (the other lenses and the inflation benchmark need quotes that a book without prices lacks)."""
    plan, buckets = _base(accounts)
    cfg = _cfg()
    if plan:
        return engine_settings.current_document(plan, buckets, cfg)
    cash = next((b.id for b in cfg.benchmarks if b.kind == "cash"), None)
    return engine_settings.current_document({"lenses": [cfg.planning], "benchmark": cash}, buckets, cfg)


def _valuation_date(entries) -> str:
    prices = [e.date for e in entries if isinstance(e, bdata.Price)]
    if prices:
        return max(prices).isoformat()
    transactions = [e.date for e in entries if isinstance(e, bdata.Transaction)]
    return (max(transactions) if transactions else date.today()).isoformat()


def settings(journal: str, document: dict | None = None) -> dict:
    """`{settings, choices}` of a book: `document` when given, else the book's default document."""
    entries, _ = _load(journal)
    return _encode({
        "settings": document if document is not None else _default_document(_accounts(entries)),
        "choices": engine_settings.choices(entries, _cfg()),
    })


def validate_settings(journal: str, document) -> dict:
    """The normalised `document`; raises SettingsError naming every offender."""
    entries, _ = _load(journal)
    accounts = engine_settings.choices(entries, _cfg())["accounts"]
    return _encode(engine_settings.validate_document(document, _cfg(), accounts))


def views(journal: str, document: dict | None = None) -> dict:
    """Every view of the book by name (`views.VIEWS`), computed with `document` or the book's
    default settings and valued at the book's latest price date."""
    entries, options = _load(journal)
    accounts = _accounts(entries)
    plan, buckets = _base(accounts)
    data = engine_views.Data(entries, options, plan, buckets, _cfg())
    if document is None:
        document = _default_document(accounts)
    with config.valuation_as_of(_valuation_date(entries)):
        return _encode(engine_settings.compute_views(data, document))


def _num(value: Decimal | None) -> str | None:
    return None if value is None else format(value, "f")


def _posting(p) -> dict:
    cost, price = p.cost, p.price
    return {
        "account": p.account, "units": _num(p.units.number), "currency": p.units.currency,
        "cost": _num(cost.number) if cost else None,
        "cost_currency": cost.currency if cost else None,
        "cost_date": cost.date.isoformat() if cost and cost.date else None,
        "price": _num(price.number) if price else None,
        "price_currency": price.currency if price else None,
    }


def transactions(journal: str, limit: int = 50, before: int | None = None,
                 account: str | None = None) -> dict:
    """`{items, next}`: transactions newest first with their postings (numbers as decimal strings).

    An id is the transaction's 1-based position among the book's transactions. `before` keeps
    ids below it and `account` keeps transactions with a posting on an account starting with it.
    `next` is the id to pass as `before` for the following page, or None on the last page.
    """
    if not isinstance(limit, int) or not 1 <= limit <= MAX_PAGE:
        raise ValueError(f"limit must be an integer from 1 to {MAX_PAGE}")
    entries, _ = _load(journal)
    numbered = [(i, e) for i, e in enumerate((e for e in entries if isinstance(e, bdata.Transaction)), 1)]
    items: list[dict] = []
    more = False
    for tx_id, t in reversed(numbered):
        if before is not None and tx_id >= before:
            continue
        if account and not any(p.account.startswith(account) for p in t.postings):
            continue
        if len(items) == limit:
            more = True
            break
        items.append({
            "id": tx_id, "date": t.date.isoformat(), "flag": t.flag or "*", "payee": t.payee,
            "narration": t.narration or "", "tags": sorted(t.tags or ()),
            "postings": [_posting(p) for p in t.postings],
        })
    return {"items": items, "next": items[-1]["id"] if more else None}


# --- the validation gate -------------------------------------------------------------------


def _token(pattern: re.Pattern, kind: str):
    def check(value) -> str | None:
        if not isinstance(value, str) or not pattern.fullmatch(value):
            return f"{kind} {value!r} is not valid beancount"
        return None
    return check


_account = _token(_ACCOUNT, "account")
_currency = _token(_CURRENCY, "currency")
_tag = _token(_TAG, "tag or link")
_flag = _token(_FLAG, "flag")


def _text(value: str) -> str | None:
    if _CONTROL.search(value):
        return f"text {value!r} contains a line break or control character"
    return None


def _entry_problems(entry) -> list[str]:
    """Why `entry` could not be written back as beancount text, one message per offending value."""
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
    return [problem for check, value in checks if (problem := check(value))]


def _limit_problems(entries: list) -> list[str]:
    """Messages for each per-book cap the combined entries exceed."""
    transactions_ = accounts = prices = 0
    commodities: set[str] = set()
    for e in entries:
        if isinstance(e, bdata.Transaction):
            transactions_ += 1
            commodities.update(p.units.currency for p in e.postings)
        elif isinstance(e, bdata.Open):
            accounts += 1
        elif isinstance(e, bdata.Price):
            prices += 1
            commodities.update((e.currency, e.amount.currency))
        elif isinstance(e, bdata.Commodity):
            commodities.add(e.currency)
    found = []
    for name, count, cap in (("transactions", transactions_, MAX_TRANSACTIONS),
                             ("accounts", accounts, MAX_ACCOUNTS),
                             ("commodities", len(commodities), MAX_COMMODITIES),
                             ("prices", prices, MAX_PRICES)):
        if count > cap:
            found.append(f"a book holds at most {cap} {name}; this draft would bring it to {count}")
    return found


def _unvalued_problems(entries: list, options: dict) -> list[str]:
    """Messages for each commodity the book holds that has no price path to its planning lens.

    A view values every held commodity in the planning lens at the book's latest date, so a
    commodity without a `price` directive linking it to that lens (directly or through
    another commodity) makes every view fail.
    """
    lens = _cfg().planning
    dates = [e.date for e in entries if isinstance(e, (bdata.Transaction, bdata.Price))]
    as_of = max(dates).isoformat() if dates else date.today().isoformat()
    try:
        with config.valuation_as_of(as_of):
            portfolio.query_account_values(entries, options, lens, as_of)
            portfolio.query_liabilities(entries, options, lens, as_of)
    except RuntimeError as exc:
        named = re.search(rf"no price path to {re.escape(lens)} for (.+?) \(", str(exc))
        names = named.group(1) if named else "a commodity"
        return [f"no price for {names}: the book cannot be valued in {lens}. Add a price "
                f"directive in the same draft, for example `{as_of} price {names.split(',')[0]} 10 {lens}`"]
    return []


def _check(journal: str, draft: str) -> tuple[list[str], list, str]:
    """(errors, booked draft entries, normalised journal) of the book with `draft` appended."""
    journal = _normalize(journal)
    draft = _normalize(draft)
    if _FORBIDDEN_DRAFT_LINE.search(draft):
        return [_FORBIDDEN_DRAFT_MESSAGE], [], journal
    problem = _journal_problem(journal)
    if problem:
        return [problem], [], journal
    draft_start = journal.count("\n") + 2  # first line of the draft in the combined text
    combined = journal + "\n" + draft
    problem = _parse_problem(combined)
    if problem:
        return [problem.replace("the book", "the book with the draft", 1)], [], journal
    try:
        entries, errors, options = loader.load_string(combined)
    except Exception:  # a loader crash is a rejection, never a pass
        return ["the draft could not be parsed"], [], journal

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
        messages = _limit_problems(entries) or _unvalued_problems(entries, options)
    return messages, in_draft, journal


def check_draft(journal: str, draft: str) -> list[str]:
    """Readable errors from loading the book plus `draft`; empty when the draft may be appended."""
    return _check(journal, draft)[0]


def append(journal: str, draft: str) -> str:
    """The book's text with `draft` appended in booked form.

    Raises DraftRejected, returning nothing, unless the book plus the draft loads with zero
    errors and the draft passes the gate (see `check_draft`).
    """
    errors, entries, journal = _check(journal, draft)
    if errors:
        raise DraftRejected(errors)
    try:
        written = _print(entries)
        reparsed, parse_errors, _ = parser.parse_string(written)
        faithful = not parse_errors and _print(reparsed) == written
    except ValueError:
        faithful = False
    if not faithful:
        raise DraftRejected(["the draft cannot be written back as beancount text"])
    return journal + ("\n" if journal else "") + written


def preview(journal: str, draft: str) -> dict:
    """`{errors, entry}`: the draft's errors, and its booked text when there are none.

    Nothing is written; `entry` is exactly what `append` would add, empty when `errors` is not.
    """
    errors, entries, _ = _check(journal, draft)
    return {"errors": errors, "entry": "" if errors else _print(entries)}


# --- plain-language summaries --------------------------------------------------------------

def _amount_text(number: Decimal) -> str:
    """A number with thousands separators and its own precision.

    A value carrying more than six decimals (an amount the booking filled in) is trimmed of
    trailing zeros, keeping at least two decimals.
    """
    if number.as_tuple().exponent < -6:
        number = number.normalize()
        if number.as_tuple().exponent > -2:
            number = number.quantize(Decimal("0.01"))
    return f"{number:,f}"


def _money(number: Decimal, currency: str) -> str:
    return f"{_amount_text(number)} {currency}"


def _known(value):
    """`value` unless it is absent or the parser's placeholder for a missing component."""
    return None if value is None or value is MISSING else value


def _unit_price(posting) -> Decimal | None:
    """The per-unit cost of a lot posting, when it states one."""
    cost = posting.cost
    return _known(getattr(cost, "number_per", None)) if cost is not None else None


def _broker(account: str) -> str | None:
    """The broker named by `Assets:Broker:<Broker>:...` or `Equity:Funding:<Broker>`."""
    parts = account.split(":")
    if len(parts) >= 3 and parts[:2] in (["Assets", "Broker"], ["Equity", "Funding"]):
        return parts[2]
    return None


def _is_instrument(account: str) -> bool:
    parts = account.split(":")
    return len(parts) == 4 and parts[:2] == ["Assets", "Broker"]


def _is_cash(account: str) -> bool:
    parts = account.split(":")
    return len(parts) >= 5 and parts[:2] == ["Assets", "Broker"]


def _is_funding(account: str) -> bool:
    return account.startswith("Equity:Funding:")


def _stated(amount):
    """`amount` when it carries a number, else None (an interpolated leg left blank)."""
    if isinstance(amount, Amount) and isinstance(amount.number, Decimal):
        return amount
    return None


def _describe_transaction(txn: bdata.Transaction) -> dict:
    """`{kind, title, lines}` of one transaction, classified by its posting pattern.

    A leg whose amount is left blank has no units here, so unbooked text is read as far as
    its stated numbers go.
    """
    txn = txn._replace(postings=[p._replace(units=_stated(p.units), price=_stated(p.price))
                                 for p in txn.postings])
    posts = [p for p in txn.postings if p.units is not None and p.units.number is not None]
    accounts = [p.account for p in txn.postings]
    lots = [p for p in txn.postings if _is_instrument(p.account) and p.units is not None]
    cash = [p for p in posts if _is_cash(p.account)]
    funding = [p for p in posts if _is_funding(p.account)]
    fees = [p for p in posts if p.account == "Expenses:Commissions"]
    gains = [p for p in txn.postings if p.account == "Income:Capital-Gains"]
    dated = f"Date {txn.date.isoformat()}"

    def income(name: str) -> bool:
        return name in accounts

    def other() -> dict:
        lines = [dated]
        for p in txn.postings:
            amount = _money(p.units.number, p.units.currency) if p.units and p.units.number is not None else "-"
            lines.append(f"{p.account}: {amount}")
        return {"kind": "other", "title": f"Other entry with {len(txn.postings)} postings", "lines": lines}

    if gains:
        sold = [p for p in lots if p.units.number is not None and p.units.number < 0]
        if not sold:
            return other()
        units = -sum(p.units.number for p in sold)
        symbol, broker = sold[0].units.currency, _broker(sold[0].account)
        price = sold[0].price
        lines = [dated]
        if price is not None:
            lines.append(f"Price {_money(price.number, price.currency)}")
        if funding:
            kind, verb, proceeds = "sell", "Sell", funding[0].units
        elif cash:
            kind, verb, proceeds = "redemption", "Redeem", cash[0].units
        else:
            return other()
        lines.append(f"Total {_money(abs(proceeds.number), proceeds.currency)}")
        realized = gains[0].units
        if realized is not None and realized.number is not None and realized.number != 0:
            word = "gain" if realized.number < 0 else "loss"
            lines.append(f"Realized {word} {_money(abs(realized.number), realized.currency)}")
        return {"kind": kind, "title": f"{verb} {_amount_text(units)} {symbol} on {broker}", "lines": lines}

    if income("Income:Contributions") and (funding or cash):
        leg = (funding or cash)[0]
        broker = _broker(leg.account)
        amount = _money(abs(leg.units.number), leg.units.currency)
        into = leg.units.number > 0
        where = f"{broker} funding" if funding else f"{broker} cash"
        title = f"Contribution of {amount} to {broker}" if into else f"Withdrawal of {amount} from {broker}"
        return {"kind": "contribution", "title": title,
                "lines": [dated, f"{'Credited to' if into else 'Taken from'} {where}"]}

    if income("Income:Dividends") and cash:
        leg = cash[0]
        amount = _money(abs(leg.units.number), leg.units.currency)
        return {"kind": "income", "title": f"Dividend {amount} on {_broker(leg.account)}",
                "lines": [dated, f"Total {amount}"]}

    if income("Income:Yield"):
        arrived = [p for p in lots + cash if p.units.number is not None and p.units.number > 0]
        if arrived:
            leg = arrived[0]
            amount = _money(leg.units.number, leg.units.currency)
            lines = [dated]
            value = next((p.units for p in txn.postings
                          if p.account == "Income:Yield" and p.units is not None and p.units.number is not None), None)
            if value is not None:
                lines.append(f"Value {_money(abs(value.number), value.currency)}")
            return {"kind": "accrual", "title": f"Yield {amount} on {_broker(leg.account)}", "lines": lines}
        return other()

    if lots and not funding and not cash and not gains:
        out = [p for p in lots if p.units.number is not None and p.units.number < 0]
        into = [p for p in lots if p.units.number is not None and p.units.number > 0]
        if len(out) == 1 and len(into) == 1 and out[0].units.currency == into[0].units.currency:
            symbol = into[0].units.currency
            lines = [dated]
            basis = _unit_price(into[0])
            if basis is not None:
                acquired = getattr(into[0].cost, "date", None)
                suffix = f", acquired {acquired.isoformat()}" if acquired else ""
                lines.append(f"Cost basis {_money(basis, into[0].cost.currency)} per unit{suffix}")
            return {"kind": "transfer",
                    "title": (f"Transfer {_amount_text(into[0].units.number)} {symbol} "
                              f"from {_broker(out[0].account)} to {_broker(into[0].account)}"),
                    "lines": lines}

    bought = [p for p in lots if p.units.number is not None and p.units.number > 0 and _unit_price(p) is not None]
    if len(bought) == 1 and len(lots) == 1 and (funding or cash) and not income("Income:Yield"):
        lot = bought[0]
        symbol, broker = lot.units.currency, _broker(lot.account)
        cost = _unit_price(lot)
        cost_currency = lot.cost.currency
        qty = _amount_text(lot.units.number)
        if funding:
            lines = [dated, f"Price {_money(cost, cost_currency)}"]
            fee = sum((f.units.number for f in fees if f.units.currency == cost_currency), Decimal(0))
            if fee:
                lines.append(f"Fee {_money(fee, cost_currency)}")
            total = abs(funding[0].units.number) if funding[0].units.currency == cost_currency else cost * lot.units.number + fee
            lines.append(f"Total {_money(total, cost_currency)}")
            return {"kind": "buy", "title": f"Buy {qty} {symbol} on {broker}", "lines": lines}
        paid = cash[0].units
        return {"kind": "subscription", "title": f"Subscribe {qty} {symbol} on {broker}",
                "lines": [dated, f"NAV {_money(cost, cost_currency)}", f"Total {_money(abs(paid.number), paid.currency)}"]}

    if len(cash) == 2 and cash[0].units.currency != cash[1].units.currency and not lots:
        paid = next((p for p in cash if p.units.number < 0), None)
        received = next((p for p in cash if p.units.number > 0), None)
        if paid is not None and received is not None:
            lines = [dated]
            quoted = received.price or paid.price
            if quoted is not None:
                base = received if quoted is received.price else paid
                lines.append(f"Rate {_money(quoted.number, quoted.currency)} per {base.units.currency}")
            return {"kind": "fx",
                    "title": (f"Exchange {_money(-paid.units.number, paid.units.currency)} to "
                              f"{_money(received.units.number, received.units.currency)} on {_broker(paid.account)}"),
                    "lines": lines}

    return other()


def describe(entry: str) -> dict:
    """`{kind, title, lines}`: a plain-language reading of booked entry text.

    The reading comes only from the parsed directives (accounts, units, costs, prices); the
    narration is never used. `kind` is one of buy, sell, transfer, subscription, redemption,
    fx, income, accrual, contribution, open, price or other. An entry made of `open` and
    `price` directives alone is described by those; ahead of a transaction they add one line
    each to the transaction's summary. Several transactions in one entry are listed by title
    under the kind `other`. Raises DraftRejected when the text is not beancount.
    """
    entries, errors, _ = parser.parse_string(entry)
    if errors:
        raise DraftRejected(["the entry cannot be read as beancount text"])
    transactions = [e for e in entries if isinstance(e, bdata.Transaction)]
    opens = [e for e in entries if isinstance(e, bdata.Open)]
    prices = [e for e in entries if isinstance(e, bdata.Price)]
    extras = [f"Opens account {o.account}" for o in opens]
    extras += [f"Price {p.currency} {_money(p.amount.number, p.amount.currency)}" for p in prices]
    if len(transactions) == 1:
        summary = _describe_transaction(transactions[0])
        return {**summary, "lines": summary["lines"] + extras}
    if transactions:
        described = [_describe_transaction(t) for t in transactions]
        return {"kind": "other", "title": f"{len(transactions)} transactions",
                "lines": [d["title"] for d in described] + extras}
    if opens and not prices:
        account = opens[0].account
        parts = account.split(":")
        what = f"{parts[3]} position on {parts[2]}" if _is_instrument(account) else account
        return {"kind": "open", "title": f"Open {what}", "lines": [f"Account {o.account}" for o in opens]}
    if prices and not opens:
        first = prices[0]
        return {"kind": "price", "title": f"Price {first.currency} at {_money(first.amount.number, first.amount.currency)}",
                "lines": [f"{p.currency} {_money(p.amount.number, p.amount.currency)} on {p.date.isoformat()}" for p in prices]}
    return {"kind": "other", "title": "Other entry", "lines": extras}


def _query_cell(value):
    """A query cell as a JSON type; values with no JSON form are shown as their text."""
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    return str(value)


def query(journal: str, bql: str) -> dict:
    """`{columns, rows, truncated}` of one read-only BQL SELECT over the book.

    Only a single SELECT statement runs (a trailing semicolon is allowed), so a query can read
    the book and nothing else. At most MAX_QUERY_ROWS rows come back, `truncated` saying
    whether more existed. Raises DraftRejected for any other statement or a query the engine
    cannot run.
    """
    text = bql.strip()
    body = text[:-1].rstrip() if text.endswith(";") else text
    if not re.match(r"select\b", body, re.IGNORECASE) or ";" in body:
        raise DraftRejected(["only a single SELECT query is allowed"])
    entries, options = _load(journal)
    try:
        columns, rows = engine_bql.run_query(entries, options, body)
    except Exception as exc:  # any engine failure is a rejected query, never a crash
        raise DraftRejected([str(exc) or type(exc).__name__]) from exc
    return {
        "columns": [c.name for c in columns],
        "rows": [[_query_cell(cell) for cell in row] for row in rows[:MAX_QUERY_ROWS]],
        "truncated": len(rows) > MAX_QUERY_ROWS,
    }


def context(journal: str) -> dict:
    """What a reader needs to write entries and queries against the book: today's date, the
    valuation date, the planning lens, and the book's accounts, commodities and last
    transaction date (null when it has none)."""
    entries, _ = _load(journal)
    commodities = {e.currency for e in entries if isinstance(e, bdata.Commodity)}
    for e in entries:
        if isinstance(e, bdata.Transaction):
            for p in e.postings:
                if p.units is not None:
                    commodities.add(p.units.currency)
    dates = [e.date for e in entries if isinstance(e, bdata.Transaction)]
    return {
        "today": date.today().isoformat(),
        "valuation_date": _valuation_date(entries),
        "planning_lens": _cfg().planning,
        "accounts": _accounts(entries),
        "commodities": sorted(commodities),
        "last_transaction_date": max(dates).isoformat() if dates else None,
    }


# --- the browser entry point ---------------------------------------------------------------

PUBLIC = ("seed", "check_draft", "append", "settings", "validate_settings", "views", "transactions",
          "preview", "describe", "query", "context")


def call(name: str, args_json: str) -> str:
    """Run the function `name` with the JSON object `args_json` as keyword arguments.

    Returns `{"ok": true, "result": ...}`, or `{"ok": false, "errors": [...]}` when a draft
    is rejected or a settings document is invalid. Any other exception propagates.
    """
    if name not in PUBLIC:
        raise ValueError(f"unknown function {name!r}; expected one of {', '.join(PUBLIC)}")
    kwargs = json.loads(args_json) if args_json else {}
    if not isinstance(kwargs, dict):
        raise ValueError("the arguments must be a JSON object")
    try:
        result = globals()[name](**kwargs)
    except (DraftRejected, SettingsError) as rejected:
        return dumps({"ok": False, "errors": rejected.errors})
    return dumps({"ok": True, "result": result})
