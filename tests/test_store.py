"""Storage layer: books, journal and prices in Postgres behind the validation gate.

Runs against a real Postgres named by TEST_DATABASE_URL. Each module run creates its own
database from that server, applies the `auth` shim and the migrations, and drops it at the end.
"""

from __future__ import annotations

import os
import uuid
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

psycopg = pytest.importorskip("psycopg")
from psycopg.conninfo import conninfo_to_dict, make_conninfo  # noqa: E402

from scripts import lenses, views  # noqa: E402

SERVER_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not SERVER_URL, reason="TEST_DATABASE_URL is not set")

ROOT = Path(__file__).resolve().parent.parent
SHIM = ROOT / "tests" / "sql" / "auth_shim.sql"
MIGRATIONS = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
VALUATION = "2026-11-30"


@pytest.fixture(scope="module")
def db_url():
    name = f"bl_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(SERVER_URL, autocommit=True) as admin:
        admin.execute(f'create database "{name}"')
    url = make_conninfo(SERVER_URL, dbname=name)
    with psycopg.connect(url, autocommit=True) as conn:
        for path in (SHIM, *MIGRATIONS):
            conn.execute(path.read_text(encoding="utf-8"))
    yield url
    with psycopg.connect(SERVER_URL, autocommit=True) as admin:
        admin.execute(f'drop database "{name}" with (force)')


@pytest.fixture(scope="module")
def conn(db_url):
    from backend import store

    with store.connect(db_url) as c:
        yield c


def new_user(conn) -> uuid.UUID:
    user_id = uuid.uuid4()
    conn.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{user_id}@example.test"))
    return user_id


@pytest.fixture(scope="module")
def demo_book(conn):
    from backend import store

    return store.create_book(conn, new_user(conn), seed="demo")


@pytest.fixture(autouse=True)
def valuation_date(monkeypatch):
    monkeypatch.setenv("VALUATION_DATE", VALUATION)


def test_migrations_create_the_schema(conn):
    tables = {r[0] for r in conn.execute(
        "select table_name from information_schema.tables where table_schema = 'public'")}
    assert {"books", "commodities", "accounts", "transactions", "postings", "prices",
            "account_balances"} <= tables
    rls = dict(conn.execute(
        "select relname, relrowsecurity from pg_class where relname = any(%s)",
        (["books", "commodities", "accounts", "transactions", "postings", "prices"],)).fetchall())
    assert all(rls.values()) and len(rls) == 6


def test_connect_reads_the_environment(db_url, monkeypatch):
    from backend import store

    monkeypatch.setenv("DATABASE_URL", db_url)
    with store.connect() as c:
        assert c.execute("select 1").fetchone() == (1,)


def test_demo_seed_round_trips_to_the_file_demo(conn, demo_book, data, plan, buckets, cfg):
    from backend import store

    assert demo_book.version == 1
    assert demo_book.options["booking_method"] == "FIFO"
    assert demo_book.options["operating_currencies"] == ["USD", "EUR"]
    stored = store.book_data(conn, demo_book, plan, buckets)
    from_files = views.Data(data[0], data[1], plan, buckets, cfg)
    for name in ("allocation", "goals", "snapshot", "holdings", "drift"):
        assert views.VIEWS[name](stored) == views.VIEWS[name](from_files), name
    snap = views.VIEWS["snapshot"](stored)
    assert snap["lens_totals"] and snap["summary"]


def test_stored_entries_match_the_file_ledger(conn, demo_book, entries):
    from beancount.core import data as bdata
    from backend import store

    stored, _ = store.load(conn, demo_book)
    count = lambda es, t: sum(isinstance(e, t) for e in es)  # noqa: E731
    for kind in (bdata.Transaction, bdata.Open, bdata.Commodity, bdata.Price):
        assert count(stored, kind) == count(entries, kind), kind.__name__


def test_account_balances_equal_beancount_units(conn, demo_book, entries):
    expected: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    for e in entries:
        if type(e).__name__ == "Transaction":
            for p in e.postings:
                expected[(p.account, p.units.currency)] += p.units.number
    rows = conn.execute(
        "select account, currency, units from account_balances where book_id = %s",
        (demo_book.id,)).fetchall()
    got = {(a, c): u for a, c, u in rows}
    assert got == {k: v for k, v in expected.items()}
    assert any(k[0].startswith("Assets:Broker:") for k in got)


def test_render_is_deterministic(conn, demo_book):
    from backend import store

    assert store.render(conn, demo_book) == store.render(conn, demo_book)


def _lot_account(conn, book):
    """An account holding at least one lot, with its commodity and lot cost."""
    return conn.execute(
        """select p.account, p.currency, p.cost_currency from postings p
           join transactions t on t.id = p.transaction_id
           where t.book_id = %s and p.cost is not null and p.account like 'Assets:Broker:%%'
           group by 1, 2, 3 having sum(p.units) > 2 limit 1""", (book.id,)).fetchone()


def _fresh_demo(conn):
    from backend import store

    return store.create_book(conn, new_user(conn), seed="demo")


def test_valid_draft_inserts_booked_postings_and_bumps_version(conn):
    from backend import store

    book = _fresh_demo(conn)
    account, commodity, cost_ccy = _lot_account(conn, book)
    broker = account.split(":")[2]
    draft = f"""
2026-12-01 * "Buy {commodity}"
  {account}  1 {commodity} {{10.00 {cost_ccy}}}
  Equity:Funding:{broker}

2026-12-02 * "Sell {commodity}"
  {account}  -1 {commodity} {{}} @ 11.00 {cost_ccy}
  Equity:Funding:{broker}  11.00 {cost_ccy}
  Income:Capital-Gains
"""
    assert store.validate_draft(conn, book, draft) == []
    before = conn.execute("select count(*) from transactions where book_id = %s", (book.id,)).fetchone()[0]
    ids = store.append_draft(conn, book, draft)
    assert len(ids) == 2
    after = conn.execute("select count(*) from transactions where book_id = %s", (book.id,)).fetchone()[0]
    assert after == before + 2
    assert conn.execute("select version from books where id = %s", (book.id,)).fetchone()[0] == 2

    items, _ = store.list_transactions(conn, book, limit=2)
    sell = next(i for i in items if i["narration"].startswith("Sell"))
    lot = next(p for p in sell["postings"] if p["account"] == account)
    assert lot["cost"] is not None and lot["cost_date"] is not None and lot["units"] == "-1"
    gains = [p for p in sell["postings"] if p["account"] == "Income:Capital-Gains"]
    assert gains and Decimal(gains[0]["units"]) != 0  # booked: the computed gain is stored

    # the stored book reloads cleanly with the appended entries
    store.load(conn, store.get_book(conn, book.user_id))


@pytest.mark.parametrize("draft, needle", [
    ('2026-12-01 * "x"\n  Assets:Broker:Alpha:Cash:USD  10 USD\n  Income:Contributions  -5 USD\n', "balance"),
    ('2026-12-01 * "x"\n  Assets:Nowhere  10 USD\n  Income:Contributions\n', "Nowhere"),
    ("2026-12-01 balance Assets:Broker:Alpha:Cash:USD  1 USD\n", "Balance"),
    ('2026-12-01 note Assets:Broker:Alpha:Cash:USD "hi"\n', "Note"),
    ('option "booking_method" "LIFO"\n', "option"),
])
def test_invalid_drafts_insert_nothing(conn, draft, needle):
    from backend import store

    book = _fresh_demo(conn)
    errors = store.validate_draft(conn, book, draft)
    assert errors and any(needle.lower() in e.lower() for e in errors), errors
    with pytest.raises(store.DraftRejected) as exc:
        store.append_draft(conn, book, draft)
    assert exc.value.errors == errors
    assert conn.execute("select version from books where id = %s", (book.id,)).fetchone()[0] == 1
    assert conn.execute("select count(*) from transactions where book_id = %s", (book.id,)).fetchone()[0] == \
        conn.execute("select count(*) from transactions where book_id = %s", (demo_book_id(conn),)).fetchone()[0]


def demo_book_id(conn):
    return conn.execute("select id from books order by created_at limit 1").fetchone()[0]


def test_empty_book_accepts_opens_then_transactions(conn):
    from backend import store

    book = store.create_book(conn, new_user(conn), seed="empty", title="Mine")
    assert book.title == "Mine" and book.lenses == store.demo_lenses()
    draft = """
2026-01-01 open Assets:Bank:Cash USD
2026-01-01 open Equity:Opening USD
2026-01-02 * "Opening balance"
  Assets:Bank:Cash  100 USD
  Equity:Opening
"""
    ids = store.append_draft(conn, book, draft)
    assert len(ids) == 1
    items, next_id = store.list_transactions(conn, book)
    assert [i["narration"] for i in items] == ["Opening balance"] and next_id is None
    assert items[0]["postings"][1]["units"] == "-100"
    assert conn.execute("select count(*) from accounts where book_id = %s", (book.id,)).fetchone()[0] == 2


def test_list_transactions_pages_and_filters(conn, demo_book):
    from backend import store

    first, nxt = store.list_transactions(conn, demo_book, limit=5)
    assert len(first) == 5 and nxt == first[-1]["id"]
    second, _ = store.list_transactions(conn, demo_book, limit=5, before=nxt)
    assert max(i["id"] for i in second) < nxt
    only, _ = store.list_transactions(conn, demo_book, limit=20, account_prefix="Assets:Broker:Alpha")
    assert only and all(any(p["account"].startswith("Assets:Broker:Alpha") for p in i["postings"]) for i in only)


def test_book_lifecycle(conn):
    from backend import store

    user = new_user(conn)
    assert store.get_book(conn, user) is None
    book = store.create_book(conn, user, seed="empty")
    assert store.get_book(conn, user).id == book.id
    with pytest.raises(store.BookExists):
        store.create_book(conn, user, seed="empty")
    store.delete_book(conn, book)
    assert store.get_book(conn, user) is None


def test_row_level_security_isolates_users(conn, db_url):
    from backend import store

    user_a, user_b = new_user(conn), new_user(conn)
    a = store.create_book(conn, user_a, seed="demo")
    b = store.create_book(conn, user_b, seed="empty")
    tables = ("books", "commodities", "accounts", "transactions", "prices")
    with psycopg.connect(db_url) as c:
        with c.transaction():
            c.execute("set local role authenticated")
            c.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user_a),))
            assert {r[0] for r in c.execute("select id from books")} == {a.id}
            for table in tables[1:]:
                assert c.execute(f"select count(*) from {table} where book_id = %s", (b.id,)).fetchone()[0] == 0
            assert c.execute("select count(*) from transactions").fetchone()[0] > 0
            assert c.execute("select count(*) from postings").fetchone()[0] > 0
            assert c.execute("select count(*) from account_balances where book_id = %s", (b.id,)).fetchone()[0] == 0
    with psycopg.connect(db_url) as c:
        with c.transaction():
            c.execute("set local role authenticated")
            c.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user_b),))
            assert c.execute("select count(*) from transactions").fetchone()[0] == 0
            assert c.execute("select count(*) from books where id = %s", (a.id,)).fetchone()[0] == 0
    assert store.get_book(conn, user_a) is not None


API_TABLES = ("books", "commodities", "accounts", "transactions", "postings", "prices")


def _as(c, role: str, user: uuid.UUID | None = None):
    c.execute(f"set local role {role}")
    if user is not None:
        c.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user),))


@pytest.mark.parametrize("statement", [
    "insert into books (user_id, title) values ('{user}', 'x')",
    "insert into commodities (book_id, symbol, date) values ('{book}', 'X', '2026-01-01')",
    "insert into accounts (book_id, name, open_date) values ('{book}', 'Assets:X', '2026-01-01')",
    "insert into transactions (book_id, date) values ('{book}', '2026-01-01')",
    "insert into postings (transaction_id, position, account, units, currency) values (1, 0, 'A:B', 1, 'USD')",
    "insert into prices (book_id, date, commodity, amount, currency) values ('{book}', '2026-01-01', 'X', 1, 'USD')",
    "update books set title = 'x'",
    "update commodities set symbol = 'X'",
    "update accounts set name = 'x'",
    "update transactions set narration = 'x'",
    "update postings set currency = 'X'",
    "update prices set amount = 2",
    "delete from books",
    "delete from commodities",
    "delete from accounts",
    "delete from transactions",
    "delete from postings",
    "delete from prices",
    "truncate books cascade",
    "truncate postings",
])
def test_signed_in_users_cannot_write_through_postgrest(conn, db_url, statement):
    # PostgREST runs as `authenticated`: a write that reached the tables would skip the
    # validation gate, so the role holds no write privilege on any table.
    from backend import store

    user = new_user(conn)
    book = store.create_book(conn, user, seed="demo")
    sql = statement.format(user=user, book=book.id)
    with psycopg.connect(db_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():
                _as(c, "authenticated", user)
                c.execute(sql)


def test_authenticated_holds_only_select_on_the_tables_and_view(conn):
    rows = conn.execute(
        "select table_name, privilege_type from information_schema.role_table_grants "
        "where table_schema = 'public' and grantee = 'authenticated'").fetchall()
    assert {r[1] for r in rows} == {"SELECT"}
    assert {r[0] for r in rows} == {*API_TABLES, "account_balances"}


def test_policies_are_select_only(conn):
    rows = conn.execute("select tablename, cmd from pg_policies where schemaname = 'public'").fetchall()
    assert {r[0] for r in rows} == set(API_TABLES)
    assert {r[1] for r in rows} == {"SELECT"}


@pytest.mark.parametrize("table", [*API_TABLES, "account_balances"])
def test_anon_can_read_nothing(conn, db_url, table):
    from backend import store

    store.create_book(conn, new_user(conn), seed="empty")
    with psycopg.connect(db_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():
                _as(c, "anon")
                c.execute(f"select * from {table}")


def test_account_balances_respects_row_level_security(conn, db_url):
    from backend import store

    user_a, user_b = new_user(conn), new_user(conn)
    store.create_book(conn, user_a, seed="demo")
    b = store.create_book(conn, user_b, seed="empty")
    with psycopg.connect(db_url) as c:
        with c.transaction():
            _as(c, "authenticated", user_b)
            assert c.execute("select count(*) from account_balances").fetchone()[0] == 0
            assert c.execute("select count(*) from account_balances where book_id = %s", (b.id,)).fetchone()[0] == 0


def test_connections_never_prepare_statements(db_url):
    # Supabase's pooler runs in transaction mode, where a prepared statement may land on
    # another server connection; connections must send every statement unprepared.
    from backend import store

    with store.connect(db_url) as conn:
        assert conn.prepare_threshold is None


def test_pooler_urls_drop_parameters_libpq_rejects():
    from backend import store

    url = "postgres://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require&supa=base-pooler.x&pgbouncer=true"
    assert store.libpq_url(url) == "postgres://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require"
    assert store.libpq_url("postgresql://localhost/db") == "postgresql://localhost/db"
