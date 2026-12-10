"""The master-key rotation script: every data key moves to the first master key, intact."""

from __future__ import annotations

import base64
import os
import uuid

import pytest

psycopg = pytest.importorskip("psycopg")

from backend import crypt, db  # noqa: E402
from backend.store import Store  # noqa: E402
from scripts import rewrap_keys  # noqa: E402


def master(kid):
    return f"{kid}:" + base64.b64encode(os.urandom(32)).decode()


@pytest.fixture
def keys(bl_api_url, vault_db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", bl_api_url)
    monkeypatch.setenv("DATABASE_ADMIN_URL", vault_db_url)
    old, new = master("old"), master("new")
    monkeypatch.setenv("DATA_MASTER_KEY", old)
    # The database lives as long as the module: only this test's users matter.
    with db.admin_tx() as conn:
        conn.execute("delete from auth.users")
    return monkeypatch, old, new


def book_for_user(document):
    user_id = uuid.uuid4()
    with db.admin_tx() as conn:
        conn.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{user_id}@example.test"))
    with db.user_tx(user_id) as conn:
        store = Store(conn, user_id)
        store.create_book("empty")
        store.put_settings(document)
    return user_id


def wrapped_key(user_id):
    with db.admin_tx() as conn:
        return conn.execute("select data_key from books where user_id = %s", (user_id,)).fetchone()[0]


def test_every_key_moves_to_the_first_master_key_and_the_data_stays_readable(keys, capsys):
    monkeypatch, old, new = keys
    users = [book_for_user({"currency": "USD", "n": n}) for n in range(3)]
    before = {u: wrapped_key(u) for u in users}
    assert all(w.startswith("old:") for w in before.values())

    monkeypatch.setenv("DATA_MASTER_KEY", f"{new},{old}")
    assert rewrap_keys.main(["--dry-run"]) == 0
    assert "would rewrap 3, current 0, failed 0" in capsys.readouterr().out
    assert {u: wrapped_key(u) for u in users} == before

    assert rewrap_keys.main([]) == 0
    assert "rewrapped 3, current 0, failed 0" in capsys.readouterr().out
    after = {u: wrapped_key(u) for u in users}
    assert all(w.startswith("new:") for w in after.values())
    for n, user_id in enumerate(users):
        with db.user_tx(user_id) as conn:
            assert Store(conn, user_id).settings() == {"currency": "USD", "n": n}
        assert crypt.unwrap(after[user_id]) == crypt.unwrap(before[user_id])

    # A repeat finds nothing to do, and the old entry can then be dropped.
    assert rewrap_keys.main([]) == 0
    assert "rewrapped 0, current 3, failed 0" in capsys.readouterr().out
    monkeypatch.setenv("DATA_MASTER_KEY", new)
    with db.user_tx(users[0]) as conn:
        assert Store(conn, users[0]).settings()["n"] == 0


def test_a_key_no_entry_opens_is_counted_and_fails_the_run_without_stopping_the_rest(keys, capsys):
    monkeypatch, old, new = keys
    good, lost = book_for_user({"n": 1}), book_for_user({"n": 2})
    with db.admin_tx() as conn:
        conn.execute("update books set data_key = %s where user_id = %s", ("gone:AAAA", lost))
    monkeypatch.setenv("DATA_MASTER_KEY", f"{new},{old}")

    assert rewrap_keys.main([]) == 1
    assert "rewrapped 1, current 0, failed 1" in capsys.readouterr().out
    assert wrapped_key(good).startswith("new:") and wrapped_key(lost) == "gone:AAAA"


def test_an_unusable_master_key_is_reported_and_writes_nothing(keys, capsys):
    monkeypatch, old, new = keys
    user_id = book_for_user({"n": 1})
    before = wrapped_key(user_id)
    monkeypatch.setenv("DATA_MASTER_KEY", "not-a-key")
    assert rewrap_keys.main([]) == 1
    assert "[STOP]" in capsys.readouterr().err
    assert wrapped_key(user_id) == before


def test_a_key_under_the_first_id_that_does_not_open_is_counted_as_failed(keys, capsys):
    monkeypatch, old, new = keys
    good, broken = book_for_user({"n": 1}), book_for_user({"n": 2})
    monkeypatch.setenv("DATA_MASTER_KEY", f"{new},{old}")
    assert rewrap_keys.main([]) == 0
    capsys.readouterr()
    # Same id as the current master key, sealed under a different secret: it names the first
    # entry but the entry cannot open it.
    foreign, _ = _wrapped_under("new")
    with db.admin_tx() as conn:
        conn.execute("update books set data_key = %s where user_id = %s", (foreign, broken))

    assert rewrap_keys.main([]) == 1
    assert "rewrapped 0, current 1, failed 1" in capsys.readouterr().out
    assert wrapped_key(broken) == foreign
    assert wrapped_key(good).startswith("new:")


def _wrapped_under(kid):
    """A wrapped data key that names `kid` but was sealed under an unrelated secret."""
    other = master(kid)
    saved = os.environ["DATA_MASTER_KEY"]
    os.environ["DATA_MASTER_KEY"] = other
    try:
        return crypt.new_data_key()
    finally:
        os.environ["DATA_MASTER_KEY"] = saved


def test_a_rewrap_that_does_not_round_trip_fails_the_row_and_leaves_it_untouched(keys, capsys, monkeypatch):
    env, old, new = keys
    user_id = book_for_user({"n": 1})
    before = wrapped_key(user_id)
    env.setenv("DATA_MASTER_KEY", f"{new},{old}")
    real_wrap = crypt.wrap
    monkeypatch.setattr(crypt, "wrap", lambda key: real_wrap(os.urandom(32)))

    assert rewrap_keys.main([]) == 1
    assert "rewrapped 0, current 0, failed 1" in capsys.readouterr().out
    assert wrapped_key(user_id) == before
