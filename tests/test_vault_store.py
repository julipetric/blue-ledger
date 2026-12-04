"""The vault table and `backend.vault`: schema, row-level security, versions and validation.

Runs against a real Postgres named by TEST_DATABASE_URL; the migrations are applied in order
over the `auth` shim in a database of its own.
"""

from __future__ import annotations

import threading
import uuid

import pytest

psycopg = pytest.importorskip("psycopg")

from backend import vault  # noqa: E402

KDF = {"alg": "argon2id", "m": 65536, "t": 3, "p": 1, "v": 19}
WRAPPED = "v1.AAAA_-bb"
BOOK = "v1." + "A" * 64


@pytest.fixture(scope="module")
def conn(vault_db_url):
    with vault.connect(vault_db_url) as c:
        yield c


def new_user(conn) -> uuid.UUID:
    user_id = uuid.uuid4()
    conn.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{user_id}@example.test"))
    return user_id


def as_role(c, role: str, user: uuid.UUID | None = None):
    c.execute(f"set local role {role}")
    if user is not None:
        c.execute("select set_config('request.jwt.claim.sub', %s, true)", (str(user),))


# --- schema --------------------------------------------------------------------------------


def test_migrations_leave_only_the_vaults_table(conn):
    tables = {r[0] for r in conn.execute(
        "select table_name from information_schema.tables where table_schema = 'public'")}
    assert tables == {"vaults"}
    columns = dict(conn.execute(
        "select column_name, data_type from information_schema.columns where table_name = 'vaults'").fetchall())
    assert columns == {"user_id": "uuid", "kdf": "jsonb", "wrapped_key": "text", "previous_wrapped_key": "text",
                       "book": "text",
                       "book_version": "bigint", "book_bytes": "integer",
                       "created_at": "timestamp with time zone", "updated_at": "timestamp with time zone"}


def test_a_new_vault_has_no_book_and_version_zero(conn):
    user = new_user(conn)
    found = vault.create_vault(conn, user, KDF, WRAPPED)
    assert (found.book_version, found.book_bytes, found.kdf, found.wrapped_key,
            found.previous_wrapped_key) == (0, 0, KDF, WRAPPED, None)
    assert vault.get_book(conn, user) is None


def test_updated_at_moves_on_every_update_and_created_at_does_not(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    created, first = conn.execute("select created_at, updated_at from vaults where user_id = %s", (user,)).fetchone()
    vault.put_book(conn, user, BOOK, 0)
    created_after, second = conn.execute(
        "select created_at, updated_at from vaults where user_id = %s", (user,)).fetchone()
    assert created_after == created and second > first


def test_the_database_enforces_the_size_caps_too(conn):
    user = new_user(conn)
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into vaults (user_id, kdf, wrapped_key) values (%s, '{}', %s)", (user, "v1." + "A" * 1100))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into vaults (user_id, kdf, wrapped_key) values (%s, '[]', 'v1.A')", (user,))
    with pytest.raises(psycopg.errors.CheckViolation):
        conn.execute("insert into vaults (user_id, kdf, wrapped_key, book) values (%s, '{}', 'v1.A', %s)",
                     (user, "v1." + "A" * vault.MAX_BOOK_BYTES))


def test_deleting_the_account_deletes_the_vault(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    conn.execute("delete from auth.users where id = %s", (user,))
    assert vault.get_vault(conn, user) is None


# --- row-level security --------------------------------------------------------------------


def test_authenticated_selects_only_its_own_vault(conn, vault_db_url):
    a, b = new_user(conn), new_user(conn)
    vault.create_vault(conn, a, KDF, WRAPPED)
    vault.create_vault(conn, b, KDF, WRAPPED)
    vault.put_book(conn, b, BOOK, 0)
    with psycopg.connect(vault_db_url) as c:
        with c.transaction():
            as_role(c, "authenticated", a)
            assert [r[0] for r in c.execute("select user_id from vaults")] == [a]
            assert c.execute("select count(*) from vaults where user_id = %s", (b,)).fetchone()[0] == 0
    with psycopg.connect(vault_db_url) as c:
        with c.transaction():
            as_role(c, "authenticated", b)
            assert c.execute("select book from vaults").fetchone() == (BOOK,)


@pytest.mark.parametrize("statement", [
    "insert into vaults (user_id, kdf, wrapped_key) values ('{user}', '{{}}', 'v1.A')",
    "update vaults set book = 'v1.A'",
    "update vaults set wrapped_key = 'v1.A'",
    "update vaults set previous_wrapped_key = 'v1.A'",
    "delete from vaults",
    "truncate vaults",
])
def test_authenticated_cannot_write(conn, vault_db_url, statement):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    with psycopg.connect(vault_db_url) as c:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with c.transaction():
                as_role(c, "authenticated", user)
                c.execute(statement.format(user=user))
    assert vault.get_vault(conn, user).wrapped_key == WRAPPED


def test_authenticated_holds_only_select_and_the_policy_is_select_only(conn):
    rows = conn.execute(
        "select table_name, privilege_type from information_schema.role_table_grants "
        "where table_schema = 'public' and grantee = 'authenticated'").fetchall()
    assert set(rows) == {("vaults", "SELECT")}
    policies = conn.execute("select tablename, cmd from pg_policies where schemaname = 'public'").fetchall()
    assert policies == [("vaults", "SELECT")]
    assert conn.execute("select relrowsecurity from pg_class where relname = 'vaults'").fetchone() == (True,)


def test_anon_can_read_and_write_nothing(conn, vault_db_url):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    assert conn.execute(
        "select count(*) from information_schema.role_table_grants where grantee = 'anon' "
        "and table_schema = 'public'").fetchone() == (0,)
    for statement in ("select * from vaults", "insert into vaults (user_id, kdf, wrapped_key) "
                      f"values ('{user}', '{{}}', 'v1.A')", "update vaults set book = 'v1.A'"):
        with psycopg.connect(vault_db_url) as c:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                with c.transaction():
                    as_role(c, "anon")
                    c.execute(statement)


# --- versions ------------------------------------------------------------------------------


def test_put_book_moves_the_version_and_needs_the_current_one(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    assert vault.put_book(conn, user, BOOK, 0) == 1
    assert vault.get_book(conn, user) == (1, BOOK)
    assert vault.get_vault(conn, user).book_bytes == len(BOOK)
    with pytest.raises(vault.VersionConflict):
        vault.put_book(conn, user, BOOK + "B", 0)
    with pytest.raises(vault.VersionConflict):
        vault.put_book(conn, user, BOOK + "B", 2)
    assert vault.put_book(conn, user, BOOK + "B", 1) == 2


def test_put_book_without_a_vault(conn):
    with pytest.raises(vault.NoVault):
        vault.put_book(conn, new_user(conn), BOOK, 0)


def test_two_writers_with_the_same_base_cannot_both_win(conn, vault_db_url):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    for round_ in range(5):
        base = vault.get_vault(conn, user).book_version
        barrier = threading.Barrier(2)
        outcomes = []

        def write(tag):
            with vault.connect(vault_db_url) as c:
                barrier.wait()
                try:
                    outcomes.append(("won", vault.put_book(c, user, f"v1.{tag}{round_}", base)))
                except vault.VersionConflict:
                    outcomes.append(("lost", None))

        threads = [threading.Thread(target=write, args=(t,)) for t in "ab"]
        [t.start() for t in threads]
        [t.join() for t in threads]
        assert sorted(o[0] for o in outcomes) == ["lost", "won"]
        assert vault.get_vault(conn, user).book_version == base + 1


def test_deleting_the_book_moves_the_version_so_stale_writers_lose(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    vault.put_book(conn, user, BOOK, 0)
    vault.delete_book(conn, user)
    found = vault.get_vault(conn, user)
    assert (found.book_version, found.book_bytes) == (2, 0)
    assert vault.get_book(conn, user) is None
    with pytest.raises(vault.VersionConflict):
        vault.put_book(conn, user, BOOK, 1)
    assert vault.put_book(conn, user, BOOK, 2) == 3
    vault.delete_book(conn, user)
    vault.delete_book(conn, user)
    assert vault.get_vault(conn, user).book_version == 4


def test_deleting_a_book_that_does_not_exist_is_a_noop(conn):
    vault.delete_book(conn, new_user(conn))
    vault.delete_book(conn, uuid.uuid4())


def test_create_vault_never_overwrites(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    vault.put_book(conn, user, BOOK, 0)
    assert vault.create_vault(conn, user, {**KDF, "m": 1}, "v1.OTHER") is None
    kept = vault.get_vault(conn, user)
    assert (kept.kdf, kept.wrapped_key, kept.book_version) == (KDF, WRAPPED, 1)


def test_rewrap_is_a_compare_and_set_on_the_wrapped_key_and_keeps_the_book(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    vault.put_book(conn, user, BOOK, 0)
    found = vault.rewrap_vault(conn, user, {**KDF, "m": 32768}, "v1.NEW", WRAPPED, WRAPPED)
    assert (found.kdf["m"], found.wrapped_key, found.previous_wrapped_key, found.book_version) == (
        32768, "v1.NEW", WRAPPED, 1)
    assert vault.get_book(conn, user) == (1, BOOK)
    with pytest.raises(vault.WrappedKeyConflict):
        vault.rewrap_vault(conn, user, KDF, "v1.THIRD", WRAPPED, None)
    assert vault.get_vault(conn, user) == found
    cleared = vault.rewrap_vault(conn, user, KDF, "v1.THIRD", "v1.NEW", None)
    assert (cleared.wrapped_key, cleared.previous_wrapped_key) == ("v1.THIRD", None)


def test_rewrap_without_a_vault(conn):
    with pytest.raises(vault.NoVault):
        vault.rewrap_vault(conn, new_user(conn), KDF, "v1.NEW", WRAPPED, None)


def test_the_previous_wrapped_key_has_the_size_constraint_of_the_wrapped_key(conn):
    import psycopg

    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    with pytest.raises(psycopg.errors.CheckViolation):
        vault.rewrap_vault(conn, user, KDF, WRAPPED, WRAPPED, "v1." + "A" * 1100)


def test_delete_vault_removes_the_book_with_it(conn):
    user = new_user(conn)
    vault.create_vault(conn, user, KDF, WRAPPED)
    vault.put_book(conn, user, BOOK, 0)
    vault.delete_vault(conn, user)
    assert vault.get_vault(conn, user) is None and vault.get_book(conn, user) is None


def test_a_vault_for_a_user_without_an_account_is_refused(conn):
    with pytest.raises(vault.NoVault):
        vault.create_vault(conn, uuid.uuid4(), KDF, WRAPPED)


# --- validation ----------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["v1.abc", "v1.A-_9", "v1." + "A" * 100])
def test_well_formed_ciphertexts_pass(value):
    assert vault.check_ciphertext(value, "x", 4096) == value


@pytest.mark.parametrize("value", ["", "v1.", "v2.abc", "abc", "v1.ab+c", "v1.ab/c", "v1.ab=", "v1.ab c",
                                   "v1.abc\n", "v1.\nabc", " v1.abc", "v1.ábc", None, 5, ["v1.a"], {"a": 1}])
def test_malformed_ciphertexts_are_refused(value):
    with pytest.raises(vault.Invalid) as error:
        vault.check_ciphertext(value, "x", 4096)
    assert not isinstance(error.value, vault.TooLarge)


def test_ciphertext_size_cap_counts_characters_and_includes_the_limit():
    vault.check_ciphertext("v1." + "A" * 7, "x", 10)
    with pytest.raises(vault.TooLarge):
        vault.check_ciphertext("v1." + "A" * 8, "x", 10)


def test_the_caps_are_those_of_the_design():
    assert (vault.MAX_BOOK_BYTES, vault.MAX_SETTINGS_BYTES, vault.MAX_WRAPPED_KEY_BYTES, vault.MAX_KDF_BYTES) == (
        4 * 1024 * 1024, 64 * 1024, 1024, 1024)


def test_a_well_formed_kdf_passes():
    assert vault.check_kdf(KDF) == KDF


@pytest.mark.parametrize("kdf", [
    None, [], "argon2id", 5,
    {**KDF, "extra": 1},
    {k: v for k, v in KDF.items() if k != "alg"},
    {k: v for k, v in KDF.items() if k != "v"},
    {**KDF, "alg": 5}, {**KDF, "alg": ""}, {**KDF, "alg": "x" * 33},
    {**KDF, "m": "65536"}, {**KDF, "m": 1.5}, {**KDF, "m": True}, {**KDF, "m": 0}, {**KDF, "t": -1},
    {**KDF, "p": None}, {**KDF, "v": 2**31},
    {"alg": "argon2id", "m": 1, "t": 1, "p": 1, "v": 1, 1: 2},
])
def test_malformed_kdf_records_are_refused(kdf):
    with pytest.raises(vault.Invalid):
        vault.check_kdf(kdf)


@pytest.mark.parametrize("value", [-1, 1.0, "1", None, True, 2**63])
def test_base_version_must_be_a_non_negative_int64(value):
    with pytest.raises(vault.Invalid):
        vault.check_base_version(value)


def test_base_version_accepts_the_range():
    assert vault.check_base_version(0) == 0
    assert vault.check_base_version(2**63 - 1) == 2**63 - 1


# --- connections ---------------------------------------------------------------------------


def test_connect_reads_the_environment(vault_db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", vault_db_url)
    with vault.connect() as c:
        assert c.execute("select 1").fetchone() == (1,)


def test_connections_never_prepare_statements(vault_db_url):
    # Supabase's pooler runs in transaction mode, where a prepared statement may land on
    # another server connection; connections must send every statement unprepared.
    with vault.connect(vault_db_url) as c:
        assert c.prepare_threshold is None


def test_pooler_urls_drop_parameters_libpq_rejects():
    url = "postgres://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require&supa=base-pooler.x&pgbouncer=true"
    assert vault.libpq_url(url) == "postgres://u:p@aws-0.pooler.supabase.com:6543/postgres?sslmode=require"
    assert vault.libpq_url("postgresql://localhost/db") == "postgresql://localhost/db"
