"""Per-user tables, the restricted `bl_api` role and `backend.db`'s per-request isolation.

Runs against a real Postgres named by TEST_DATABASE_URL. Rows are seeded through `admin_tx`;
everything else goes through `user_tx` with no `where user_id` in the SQL, so only row-level
security separates one user's rows from another's.
"""

from __future__ import annotations

import uuid

import pytest

psycopg = pytest.importorskip("psycopg")

from backend import db  # noqa: E402

TABLES = ("books", "settings", "preferences", "conversations", "proposals", "activity")


@pytest.fixture(autouse=True)
def urls(bl_api_url, vault_db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", bl_api_url)
    monkeypatch.setenv("DATABASE_ADMIN_URL", vault_db_url)
    monkeypatch.delenv("POSTGRES_URL", raising=False)


def seed(user_id: uuid.UUID) -> uuid.UUID:
    """One row per table for `user_id`, created as the database owner; returns the conversation id."""
    conversation = uuid.uuid4()
    with db.admin_tx() as conn:
        conn.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{user_id}@example.test"))
        conn.execute("insert into books (user_id, data_key, journal, kind) values (%s, 'v1.key', 'v1.j', 'empty')", (user_id,))
        conn.execute("insert into settings (user_id, document) values (%s, 'v1.doc')", (user_id,))
        conn.execute("insert into preferences (user_id) values (%s)", (user_id,))
        conn.execute("insert into conversations (id, user_id, messages) values (%s, %s, 'v1.msgs')", (conversation, user_id))
        conn.execute(
            "insert into proposals (id, conversation_id, user_id, tool_use_id, entry, summary, base_version, status)"
            " values (%s, %s, %s, 'toolu_1', 'v1.entry', 'v1.summary', 0, 'pending')",
            (uuid.uuid4(), conversation, user_id))
        conn.execute("insert into activity (user_id, kind, description) values (%s, 'chat', 'a conversation started')", (user_id,))
    return conversation


@pytest.fixture
def pair():
    a, b = uuid.uuid4(), uuid.uuid4()
    seed(a)
    seed(b)
    return a, b


def owners(conn, table: str) -> set[uuid.UUID]:
    return {row[0] for row in conn.execute(f"select user_id from {table}").fetchall()}


def counts(table: str, user_id: uuid.UUID) -> int:
    with db.admin_tx() as conn:
        return conn.execute(f"select count(*) from {table} where user_id = %s", (user_id,)).fetchone()[0]


@pytest.mark.parametrize("table", TABLES)
def test_a_reads_only_own_rows(pair, table):
    a, _ = pair
    with db.user_tx(a) as conn:
        assert owners(conn, table) == {a}


@pytest.mark.parametrize("table,assignment", [
    ("books", "journal = 'v1.hijacked'"),
    ("settings", "document = 'v1.hijacked'"),
    ("preferences", "assistant_enabled = true"),
    ("conversations", "messages = 'v1.hijacked'"),
    ("proposals", "status = 'discarded'"),
    ("activity", "description = 'hijacked'"),
])
def test_a_cannot_update_or_delete_b(pair, table, assignment):
    a, b = pair
    before = counts(table, b)
    assert before == 1
    with db.user_tx(a) as conn:
        assert conn.execute(f"update {table} set {assignment}").rowcount == 1  # only A's own row
        assert conn.execute(f"update {table} set {assignment} where user_id = %s", (b,)).rowcount == 0
        assert conn.execute(f"delete from {table} where user_id = %s", (b,)).rowcount == 0
    assert counts(table, b) == before
    with db.admin_tx() as conn:
        assert conn.execute(f"select count(*) from {table} where user_id = %s and {assignment}", (b,)).fetchone()[0] == 0


@pytest.mark.parametrize("table,columns,values", [
    ("books", "data_key, journal, kind", "'v1.k', 'v1.j', 'demo'"),
    ("settings", "document", "'v1.doc'"),
    ("preferences", "assistant_enabled", "true"),
    ("conversations", "messages", "'v1.msgs'"),
    ("activity", "kind, description", "'chat', 'x'"),
])
def test_a_cannot_insert_as_b(table, columns, values):
    a, b = uuid.uuid4(), uuid.uuid4()
    seed(a)
    seed(b)
    with db.admin_tx() as conn:
        conn.execute(f"delete from {table} where user_id = %s", (b,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.user_tx(a) as conn:
            conn.execute(f"insert into {table} (user_id, {columns}) values (%s, {values})", (b,))
    assert counts(table, b) == 0


def test_a_cannot_insert_a_proposal_as_b_or_under_bs_conversation(pair):
    a, b = pair
    with db.user_tx(b) as conn:
        b_conversation = conn.execute("select id from conversations").fetchone()[0]
    sql = ("insert into proposals (conversation_id, user_id, tool_use_id, entry, summary, base_version, status)"
           " values (%s, %s, 't', 'v1.e', 'v1.summary', 0, 'pending')")
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.user_tx(a) as conn:
            conn.execute(sql, (b_conversation, b))
    # A proposal of A's must not attach to a conversation of B's, even though the row is A's.
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db.user_tx(a) as conn:
            conn.execute(sql, (b_conversation, a))


@pytest.mark.parametrize("table", TABLES)
def test_no_user_set_sees_nothing(pair, table):
    with psycopg.connect(db.libpq_url(db.config.api_database_url())) as conn:
        assert conn.execute(f"select count(*) from {table}").fetchone()[0] == 0
        conn.execute("select set_config('app.user_id', '', true)")
        assert conn.execute(f"select count(*) from {table}").fetchone()[0] == 0


def test_setting_does_not_leak_between_transactions(pair):
    a, b = pair
    with db.user_tx(a) as conn:
        assert owners(conn, "books") == {a}
    with db.user_tx(b) as conn:
        assert owners(conn, "books") == {b}
    with psycopg.connect(db.libpq_url(db.config.api_database_url())) as conn:
        assert conn.execute("select current_setting('app.user_id', true)").fetchone()[0] in (None, "")


def test_the_setting_is_cleared_when_the_transaction_ends_on_a_reused_connection(pair):
    a, _ = pair
    with psycopg.connect(db.libpq_url(db.config.api_database_url()), autocommit=True) as conn:
        with conn.transaction():
            conn.execute("select set_config('app.user_id', %s, true)", (str(a),))
            assert conn.execute("select count(*) from books").fetchone()[0] == 1
        assert conn.execute("select count(*) from books").fetchone()[0] == 0


def test_a_failed_transaction_rolls_back(pair):
    a, _ = pair
    with pytest.raises(RuntimeError):
        with db.user_tx(a) as conn:
            conn.execute("update settings set document = 'v1.changed'")
            raise RuntimeError("boom")
    with db.user_tx(a) as conn:
        assert conn.execute("select document from settings").fetchone()[0] == "v1.doc"


def test_every_table_enables_and_forces_row_level_security(vault_db_url):
    with psycopg.connect(vault_db_url) as conn:
        rows = conn.execute(
            "select relname, relrowsecurity, relforcerowsecurity from pg_class"
            " where relname = any(%s) and relkind = 'r'", (list(TABLES),)).fetchall()
    assert {r[0] for r in rows} == set(TABLES)
    assert all(r[1] and r[2] for r in rows)


def test_bl_api_is_restricted(vault_db_url):
    with psycopg.connect(vault_db_url) as conn:
        assert conn.execute("select rolbypassrls, rolsuper, rolcreaterole, rolcreatedb from pg_roles"
                            " where rolname = 'bl_api'").fetchone() == (False, False, False, False)
        for table in TABLES:
            granted = {p for p in ("select", "insert", "update", "delete", "truncate", "references", "trigger")
                       if conn.execute("select has_table_privilege('bl_api', %s, %s)", (table, p)).fetchone()[0]}
            assert granted == {"select", "insert", "update", "delete"}, table
            for role in ("anon", "authenticated"):
                assert not conn.execute("select has_table_privilege(%s, %s, 'select')", (role, table)).fetchone()[0]
        assert not conn.execute("select has_table_privilege('bl_api', 'auth.users', 'select')").fetchone()[0]


def test_bl_api_cannot_read_auth_users(pair):
    a, _ = pair
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        with db.user_tx(a) as conn:
            conn.execute("select * from auth.users")


def test_deleting_a_user_removes_every_row(pair):
    a, b = pair
    with db.admin_tx() as conn:
        conn.execute("delete from auth.users where id = %s", (a,))
    assert all(counts(table, a) == 0 for table in TABLES)
    assert all(counts(table, b) == 1 for table in TABLES)


def test_only_the_owner_url_set_is_unavailable(vault_db_url, monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("POSTGRES_URL", vault_db_url)
    with pytest.raises(db.Unavailable):
        with db.user_tx(uuid.uuid4()):
            pass


@pytest.mark.parametrize("bad", ["", "not-a-uuid", None])
def test_a_malformed_user_id_is_refused_before_connecting(bad):
    with pytest.raises(ValueError):
        with db.user_tx(bad):
            pass


def test_missing_configuration_is_unavailable(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_ADMIN_URL", raising=False)
    with pytest.raises(db.Unavailable):
        with db.user_tx(uuid.uuid4()):
            pass
    with pytest.raises(db.Unavailable):
        with db.admin_tx():
            pass
