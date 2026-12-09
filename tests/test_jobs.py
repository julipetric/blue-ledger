"""The expiry job: conversations past their expiry and sandboxes idle for seven days.

Runs against a real Postgres named by TEST_DATABASE_URL (each module run creates and drops its
own database); Redis is `fakeredis` and Supabase Auth's admin API is a fake that removes the
user from `auth.users`, as the real service does.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import fakeredis
import pytest
import redis
from fastapi.testclient import TestClient

psycopg = pytest.importorskip("psycopg")

from backend import jobs, kv, me  # noqa: E402
from backend.main import app  # noqa: E402

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
SECRET = "cron-secret-of-at-least-sixteen-characters"
USER_TABLES = ("books", "settings", "preferences", "conversations", "proposals", "activity")


def raw(url, sql, *params):
    with psycopg.connect(url, autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


def add_user(url, *, anonymous=False, sandbox=False, last_used=None):
    """A user in `auth.users` with a book, an activity row and a preferences row."""
    user_id = uuid.uuid4()
    raw(url, "insert into auth.users (id, email, is_anonymous) values (%s, %s, %s) returning id",
        user_id, None if anonymous else f"{user_id}@example.test", anonymous)
    raw(url, "insert into books (user_id, version) values (%s, 1) returning user_id", user_id)
    raw(url, "insert into activity (user_id, kind, description) values (%s, 'export', 'Exported data')"
        " returning id", user_id)
    raw(url, "insert into preferences (user_id, sandbox, last_used_at) values (%s, %s, %s) returning user_id",
        user_id, sandbox, last_used)
    return user_id


def add_conversation(url, user_id, expires_at):
    conversation = uuid.uuid4()
    raw(url, "insert into conversations (id, user_id, expires_at) values (%s, %s, %s) returning id",
        conversation, user_id, expires_at)
    raw(url, "insert into proposals (conversation_id, user_id, tool_use_id) values (%s, %s, 'toolu_1')"
        " returning id", conversation, user_id)
    return conversation


def counts(url, user_id):
    return {table: raw(url, f"select count(*) from {table} where user_id = %s", user_id)[0][0]
            for table in USER_TABLES}


def has_auth_user(url, user_id):
    return raw(url, "select count(*) from auth.users where id = %s", user_id)[0][0] == 1


@pytest.fixture
def server(vault_db_url, monkeypatch):
    for name in ("DATABASE_URL", "POSTGRES_URL", "REDIS_URL", "KV_URL", "SUPABASE_URL",
                 "SUPABASE_SERVICE_ROLE_KEY", "CRON_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DATABASE_ADMIN_URL", vault_db_url)
    # The database lives as long as the module: every test starts without users.
    raw(vault_db_url, "delete from auth.users returning id")
    monkeypatch.setattr(kv, "_client", fakeredis.FakeRedis(decode_responses=True))
    return kv.client()


@pytest.fixture
def auth_admin(vault_db_url, monkeypatch):
    """Supabase Auth's admin API: the ids it was asked to delete, removed from `auth.users`."""
    deleted = []

    def delete(user_id):
        deleted.append(user_id)
        raw(vault_db_url, "delete from auth.users where id = %s returning id", user_id)

    monkeypatch.setattr(me, "delete_auth_user", delete)
    return deleted


def test_expired_conversations_go_and_others_stay(vault_db_url, server, auth_admin):
    user = add_user(vault_db_url)
    expired = add_conversation(vault_db_url, user, NOW - timedelta(seconds=1))
    live = add_conversation(vault_db_url, user, NOW + timedelta(hours=1))
    kept_forever = add_conversation(vault_db_url, user, None)

    assert jobs.expire(NOW) == {"conversations": 1, "sandboxes": 0}

    remaining = {row[0] for row in raw(vault_db_url, "select id from conversations where user_id = %s", user)}
    assert remaining == {live, kept_forever} and expired not in remaining
    assert raw(vault_db_url, "select count(*) from proposals where conversation_id = %s", expired) == [(0,)]
    assert raw(vault_db_url, "select count(*) from proposals where user_id = %s", user) == [(2,)]
    assert auth_admin == []


def test_idle_sandboxes_go_and_accounts_stay(vault_db_url, server, auth_admin):
    idle = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=NOW - timedelta(days=7, seconds=1))
    recent = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=NOW - timedelta(days=6))
    account = add_user(vault_db_url, last_used=NOW - timedelta(days=30))
    converted = add_user(vault_db_url, anonymous=False, sandbox=True, last_used=NOW - timedelta(days=30))
    for user in (idle, recent, account, converted):
        server.set(f"bl:views:{user}:1", "x")

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}

    assert auth_admin == [idle]
    assert not any(counts(vault_db_url, idle).values()) and not has_auth_user(vault_db_url, idle)
    assert server.keys(f"bl:*{idle}*") == []
    for kept in (recent, account, converted):
        assert all(counts(vault_db_url, kept)[table] for table in ("books", "preferences", "activity"))
        assert has_auth_user(vault_db_url, kept)
        assert len(server.keys(f"bl:*{kept}*")) == 1
    # A sandbox that linked an email is an account: its flag is cleared so it never qualifies.
    assert raw(vault_db_url, "select sandbox from preferences where user_id = %s", converted) == [(False,)]
    assert raw(vault_db_url, "select sandbox from preferences where user_id = %s", recent) == [(True,)]


def test_activity_of_a_kept_user_survives_conversation_expiry(vault_db_url, server, auth_admin):
    user = add_user(vault_db_url, last_used=NOW - timedelta(days=30))
    add_conversation(vault_db_url, user, NOW - timedelta(days=1))

    assert jobs.expire(NOW) == {"conversations": 1, "sandboxes": 0}

    assert counts(vault_db_url, user) == {"books": 1, "settings": 0, "preferences": 1,
                                          "conversations": 0, "proposals": 0, "activity": 1}
    assert has_auth_user(vault_db_url, user)


def test_one_failing_sandbox_does_not_stop_the_others_and_a_rerun_retries(
        vault_db_url, server, auth_admin, monkeypatch, caplog):
    stale = NOW - timedelta(days=8)
    first = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    second = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    third = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    working = kv.delete_user_keys

    def broken_for_second(user_id):
        if str(user_id) == str(second):
            raise redis.ConnectionError("redis is down")
        working(user_id)

    monkeypatch.setattr(kv, "delete_user_keys", broken_for_second)
    with caplog.at_level(logging.ERROR, logger="backend.jobs"):
        assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 2}
    assert [r for r in caplog.records if r.exc_info and str(second) in r.getMessage()]
    assert not has_auth_user(vault_db_url, first) and not has_auth_user(vault_db_url, third)
    assert has_auth_user(vault_db_url, second)

    monkeypatch.setattr(kv, "delete_user_keys", working)
    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}
    assert not has_auth_user(vault_db_url, second)

    # A failure of the auth deletion is isolated the same way, and counts nothing.
    fourth = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)

    def refusing(user_id):
        raise me.AuthDeletionFailed("status 500")

    monkeypatch.setattr(me, "delete_auth_user", refusing)
    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 0}
    # Its data is gone; the preferences row remains so that the next run finds it again.
    assert has_auth_user(vault_db_url, fourth)
    assert counts(vault_db_url, fourth) == {"books": 0, "settings": 0, "preferences": 1,
                                            "conversations": 0, "proposals": 0, "activity": 0}

    monkeypatch.setattr(me, "delete_auth_user", lambda user_id: auth_admin.append(user_id)
                        or raw(vault_db_url, "delete from auth.users where id = %s returning id", user_id))
    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}
    assert not has_auth_user(vault_db_url, fourth) and not any(counts(vault_db_url, fourth).values())


def after_selection(monkeypatch, change):
    """Run `change(user_ids)` between the selection of the sandboxes and their erasure."""
    select = jobs._idle_sandboxes

    def selecting(conn, now):
        selected = select(conn, now)
        change(selected)
        return selected

    monkeypatch.setattr(jobs, "_idle_sandboxes", selecting)


def test_a_sandbox_that_links_an_email_after_selection_is_kept(vault_db_url, server, auth_admin, monkeypatch):
    stale = NOW - timedelta(days=8)
    converting = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    idle = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    server.set(f"bl:views:{converting}:1", "x")
    after_selection(monkeypatch, lambda _: raw(
        vault_db_url, "update auth.users set is_anonymous = false, email = 'a@example.test'"
        " where id = %s returning id", converting))

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}

    assert auth_admin == [idle]
    assert has_auth_user(vault_db_url, converting)
    assert all(counts(vault_db_url, converting)[table] for table in ("books", "preferences", "activity"))
    assert len(server.keys(f"bl:*{converting}*")) == 1
    assert raw(vault_db_url, "select sandbox from preferences where user_id = %s", converting) == [(False,)]


def test_a_sandbox_used_after_selection_is_kept(vault_db_url, server, auth_admin, monkeypatch):
    stale = NOW - timedelta(days=8)
    busy = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    idle = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=stale)
    after_selection(monkeypatch, lambda _: raw(
        vault_db_url, "update preferences set last_used_at = %s where user_id = %s returning user_id",
        NOW - timedelta(minutes=1), busy))

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}

    assert auth_admin == [idle]
    assert has_auth_user(vault_db_url, busy) and counts(vault_db_url, busy)["books"] == 1
    assert raw(vault_db_url, "select sandbox from preferences where user_id = %s", busy) == [(True,)]


def test_a_run_erases_at_most_the_cap_and_the_next_run_takes_the_rest(vault_db_url, server, auth_admin, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_SANDBOXES_PER_RUN", 2)
    users = [add_user(vault_db_url, anonymous=True, sandbox=True, last_used=NOW - timedelta(days=8 + age))
             for age in range(3)]

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 2}
    # The longest idle go first.
    assert set(auth_admin) == {users[1], users[2]} and has_auth_user(vault_db_url, users[0])

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}
    assert not any(has_auth_user(vault_db_url, user) for user in users)


def add_sign_in(url, *, anonymous=True, age):
    """An Auth user created `age` ago, with no preferences row."""
    user_id = uuid.uuid4()
    raw(url, "insert into auth.users (id, email, is_anonymous, created_at) values (%s, %s, %s, %s) returning id",
        user_id, None if anonymous else f"{user_id}@example.test", anonymous, NOW - age)
    return user_id


def test_abandoned_anonymous_sign_ins_go_and_everything_else_stays(vault_db_url, server, auth_admin):
    abandoned = add_sign_in(vault_db_url, age=timedelta(days=7, seconds=1))
    fresh = add_sign_in(vault_db_url, age=timedelta(days=6))
    account = add_sign_in(vault_db_url, anonymous=False, age=timedelta(days=60))
    with_preferences = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=NOW - timedelta(days=1))
    raw(vault_db_url, "update auth.users set created_at = %s where id = %s returning id",
        NOW - timedelta(days=60), with_preferences)
    server.set(f"bl:views:{abandoned}:1", "x")

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}

    assert auth_admin == [abandoned] and server.keys(f"bl:*{abandoned}*") == []
    for kept in (fresh, account, with_preferences):
        assert has_auth_user(vault_db_url, kept)


def test_abandoned_sign_ins_share_the_cap_with_idle_sandboxes(vault_db_url, server, auth_admin, monkeypatch):
    monkeypatch.setattr(jobs, "MAX_SANDBOXES_PER_RUN", 2)
    sandbox = add_user(vault_db_url, anonymous=True, sandbox=True, last_used=NOW - timedelta(days=8))
    first = add_sign_in(vault_db_url, age=timedelta(days=20))
    second = add_sign_in(vault_db_url, age=timedelta(days=10))

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 2}
    assert set(auth_admin) == {sandbox, first} and has_auth_user(vault_db_url, second)

    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 1}
    assert not has_auth_user(vault_db_url, second)


def test_a_sign_in_that_gains_preferences_after_selection_is_kept(vault_db_url, server, auth_admin, monkeypatch):
    waking = add_sign_in(vault_db_url, age=timedelta(days=9))
    select = jobs._abandoned_sign_ins

    def selecting(conn, now, limit):
        selected = select(conn, now, limit)
        raw(vault_db_url, "insert into preferences (user_id, sandbox, last_used_at) values (%s, true, %s)"
            " returning user_id", waking, NOW)
        return selected

    monkeypatch.setattr(jobs, "_abandoned_sign_ins", selecting)
    assert jobs.expire(NOW) == {"conversations": 0, "sandboxes": 0}
    assert auth_admin == [] and has_auth_user(vault_db_url, waking)


def test_route_requires_the_secret(vault_db_url, server, auth_admin, monkeypatch):
    client = TestClient(app)
    user = add_user(vault_db_url)
    add_conversation(vault_db_url, user, datetime.now(timezone.utc) - timedelta(minutes=1))

    # Without CRON_SECRET the route cannot authenticate anyone.
    assert client.post("/api/jobs/expire", headers={"Authorization": f"Bearer {SECRET}"}).status_code == 503

    monkeypatch.setenv("CRON_SECRET", SECRET)
    for headers in ({}, {"Authorization": "Bearer wrong"}, {"Authorization": SECRET},
                    {"Authorization": f"Basic {SECRET}"}, {"Authorization": f"Bearer {SECRET} "},
                    {"Authorization": "Bearer "}):
        assert client.post("/api/jobs/expire", headers=headers).status_code == 401
    assert raw(vault_db_url, "select count(*) from conversations where user_id = %s", user) == [(1,)]

    response = client.post("/api/jobs/expire", headers={"Authorization": f"Bearer {SECRET}"})
    assert response.status_code == 200
    assert response.json() == {"conversations": 1, "sandboxes": 0}
    assert raw(vault_db_url, "select count(*) from conversations where user_id = %s", user) == [(0,)]


def test_route_without_a_database_is_503(server, monkeypatch):
    monkeypatch.setenv("CRON_SECRET", SECRET)
    monkeypatch.delenv("DATABASE_ADMIN_URL")
    response = TestClient(app).post("/api/jobs/expire", headers={"Authorization": f"Bearer {SECRET}"})
    assert response.status_code == 503
    assert response.json() == {"detail": "the database is unavailable"}
