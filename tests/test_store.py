"""The encrypted per-user store: round trips, ciphertext at rest, versioning and retention.

Runs against a real Postgres named by TEST_DATABASE_URL. Every `Store` is built over a
`user_tx` connection, so row-level security applies to everything these tests do.
"""

from __future__ import annotations

import base64
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone

import pytest

psycopg = pytest.importorskip("psycopg")

from backend import crypt, db  # noqa: E402
from backend.store import Exists, Gone, Store, VersionConflict  # noqa: E402
from scripts import vault  # noqa: E402


@pytest.fixture(autouse=True)
def env(bl_api_url, vault_db_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", bl_api_url)
    monkeypatch.setenv("DATABASE_ADMIN_URL", vault_db_url)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.setenv("DATA_MASTER_KEY", "k1:" + base64.b64encode(os.urandom(32)).decode())


def new_user() -> uuid.UUID:
    user_id = uuid.uuid4()
    with db.admin_tx() as conn:
        conn.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{user_id}@example.test"))
    return user_id


@pytest.fixture
def user():
    return new_user()


@pytest.fixture
def booked(user):
    """A user whose book exists, as the account flow leaves it."""
    with db.user_tx(user) as conn:
        Store(conn, user).create_book("empty")
    return user


def current_version(user_id) -> int:
    return raw("select version from books where user_id = %s", user_id)[0][0]


def raw(sql: str, *params):
    with db.admin_tx() as conn:
        return conn.execute(sql, params).fetchall()


# --- the book ------------------------------------------------------------------------------


def test_book_round_trip(user):
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        assert s.book() is None
        created = s.create_book("demo")
        assert created.kind == "demo" and created.version > 0
        assert created.journal == vault.seed("demo")
    with db.user_tx(user) as conn:
        book = Store(conn, user).book()
    assert book == created


def test_create_book_twice_raises_exists(user):
    with db.user_tx(user) as conn:
        Store(conn, user).create_book("empty")
    with db.user_tx(user) as conn:
        with pytest.raises(Exists):
            Store(conn, user).create_book("demo")
    with db.user_tx(user) as conn:
        assert Store(conn, user).book().kind == "empty"


def test_create_book_rejects_unknown_kind(user):
    with db.user_tx(user) as conn:
        with pytest.raises(ValueError):
            Store(conn, user).create_book("other")


def test_save_journal_increments_the_version(booked):
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        start = s.book().version
        assert s.save_journal("; one\n", start) == start + 1
        assert s.save_journal("; two\n", start + 1) == start + 2
    with db.user_tx(booked) as conn:
        book = Store(conn, booked).book()
    assert (book.journal, book.version) == ("; two\n", start + 2)


def test_stale_version_conflicts(booked):
    start = current_version(booked)
    with db.user_tx(booked) as conn:
        Store(conn, booked).save_journal("; first\n", start)
    with db.user_tx(booked) as conn:
        with pytest.raises(VersionConflict):
            Store(conn, booked).save_journal("; second\n", start)
    with db.user_tx(booked) as conn:
        book = Store(conn, booked).book()
    assert (book.journal, book.version) == ("; first\n", start + 1)


def test_delete_book_then_book_is_none(booked):
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.delete_book()
        assert s.book() is None
        s.delete_book()  # deleting nothing is not an error


def test_save_after_delete_raises_gone(booked):
    with db.user_tx(booked) as conn:
        Store(conn, booked).delete_book()
    with db.user_tx(booked) as conn:
        with pytest.raises(Gone):
            Store(conn, booked).save_journal("; resurrected\n", 0)
    assert raw("select count(*) from books where user_id = %s", booked) == [(0,)]


def test_recreated_book_starts_above_every_earlier_version(booked):
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        first = s.book().version
        newest = s.save_journal("; two\n", s.save_journal("; one\n", first))
        s.delete_book()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        book = s.create_book("empty")
        assert book.version > newest
        assert s.save_journal("; next\n", book.version) == book.version + 1
        with pytest.raises(VersionConflict):
            s.save_journal("; stale\n", newest)


def test_delete_book_removes_what_its_key_protected(booked):
    cid = uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.put_settings({"currency": "USD"})
        s.save_conversation(cid, MESSAGES, "forever")
        s.add_proposal(cid, "toolu_1", ENTRY, {"kind": "buy"}, 0)
        s.delete_book()
    for table in ("settings", "conversations", "proposals"):
        assert raw(f"select count(*) from {table} where user_id = %s", booked) == [(0,)]
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.create_book("empty")
        assert s.settings() is None
        assert s.list_conversations() == []
        out = s.export()
    assert out["settings"] is None and out["conversations"] == []


def test_delete_book_waits_for_a_writer_that_holds_the_key_and_leaves_no_ciphertext_behind(booked):
    """A writer that read the data key before the book was deleted finishes first; the delete
    then removes what it wrote."""
    cid = uuid.uuid4()
    deleted = threading.Event()

    def delete():
        with db.user_tx(booked) as conn:
            Store(conn, booked).delete_book()
        deleted.set()

    with db.user_tx(booked) as conn:
        writer = Store(conn, booked)
        writer.book()  # reads the data key
        thread = threading.Thread(target=delete)
        thread.start()
        assert not deleted.wait(1.0), "the delete did not wait for the writer"
        writer.save_conversation(cid, MESSAGES, "forever")
        writer.put_settings({"currency": "USD"})
    thread.join(10)
    assert deleted.is_set()
    for table in ("books", "conversations", "settings"):
        assert raw(f"select count(*) from {table} where user_id = %s", booked) == [(0,)]
    with db.user_tx(booked) as conn:  # the account keeps working
        store = Store(conn, booked)
        store.create_book("empty")
        store.save_conversation(cid, MESSAGES, "none")
        assert store.conversation(cid).messages == MESSAGES


def test_a_writer_that_starts_after_the_delete_finds_no_book(booked):
    with db.user_tx(booked) as conn:
        Store(conn, booked).delete_book()
    with db.user_tx(booked) as conn:
        with pytest.raises(Gone):
            Store(conn, booked).save_conversation(uuid.uuid4(), MESSAGES, "none")
    assert raw("select count(*) from conversations where user_id = %s", booked) == [(0,)]


# --- settings ------------------------------------------------------------------------------


def test_settings_round_trip(booked):
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        assert s.settings() is None
        s.put_settings({"currency": "USD", "goals": [1, 2]})
        s.put_settings({"currency": "EUR"})
    with db.user_tx(booked) as conn:
        assert Store(conn, booked).settings() == {"currency": "EUR"}


def test_settings_without_a_book_raise_gone(user):
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        assert s.settings() is None
        with pytest.raises(Gone):
            s.put_settings({"currency": "USD"})


# --- preferences ---------------------------------------------------------------------------


def test_preferences_default_without_a_row(user):
    with db.user_tx(user) as conn:
        prefs = Store(conn, user).preferences()
    assert prefs.assistant_enabled is False
    assert prefs.retention == "none"
    assert prefs.consent_version is None and prefs.consented_at is None
    assert prefs.sandbox is False and prefs.last_used_at is None
    assert raw("select count(*) from preferences where user_id = %s", user) == [(0,)]


def test_put_preferences_round_trip(user):
    now = datetime.now(timezone.utc)
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        first = s.put_preferences(assistant_enabled=True, consent_version=1, consented_at=now)
        assert first.assistant_enabled and first.consent_version == 1 and first.retention == "none"
        second = s.put_preferences(retention="30d")
        assert second.retention == "30d" and second.assistant_enabled and second.consent_version == 1
    with db.user_tx(user) as conn:
        assert Store(conn, user).preferences() == second


def test_put_preferences_rejects_unknown_fields_and_values(user):
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        with pytest.raises(ValueError):
            s.put_preferences(user_id=uuid.uuid4())
        with pytest.raises(ValueError):
            s.put_preferences(retention="always")


def test_touch_sets_last_used_at(user):
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        s.touch()
        first = s.preferences().last_used_at
    assert first is not None
    assert abs(datetime.now(timezone.utc) - first) < timedelta(minutes=1)
    with db.user_tx(user) as conn:
        Store(conn, user).touch()
        second = Store(conn, user).preferences().last_used_at
    assert second > first


# --- conversations -------------------------------------------------------------------------


MESSAGES = [{"role": "user", "content": "How is my allocation?"}, {"role": "assistant", "content": [{"type": "text", "text": "Fine."}]}]


def test_conversation_round_trip(booked):
    cid = uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        assert s.conversation(cid) is None
        s.save_conversation(cid, MESSAGES[:1], "none")
        s.save_conversation(cid, MESSAGES, "none")
    with db.user_tx(booked) as conn:
        conv = Store(conn, booked).conversation(cid)
        assert conv.id == cid and conv.messages == MESSAGES
        assert [c.id for c in Store(conn, booked).list_conversations()] == [cid]


def test_save_conversation_without_a_book_raises_gone(user):
    with db.user_tx(user) as conn:
        with pytest.raises(Gone):
            Store(conn, user).save_conversation(uuid.uuid4(), MESSAGES, "none")


@pytest.mark.parametrize("retention,delta", [
    ("none", timedelta(hours=24)),
    ("30d", timedelta(days=30)),
    ("forever", None),
])
def test_retention_sets_expiry(booked, retention, delta):
    cid = uuid.uuid4()
    with db.user_tx(booked) as conn:
        Store(conn, booked).save_conversation(cid, MESSAGES, retention)
    with db.user_tx(booked) as conn:
        expires = Store(conn, booked).conversation(cid).expires_at
    if delta is None:
        assert expires is None
    else:
        assert abs((expires - datetime.now(timezone.utc)) - delta) < timedelta(minutes=1)


def expiry_of(user, cid):
    return raw("select expires_at, updated_at from conversations where id = %s and user_id = %s", cid, user)[0]


def test_shortening_retention_caps_the_conversations_that_exist(booked):
    forever, month, recent = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        for cid, retention in ((forever, "forever"), (month, "30d"), (recent, "none")):
            s.save_conversation(cid, MESSAGES, retention)
        conn.execute("update conversations set updated_at = now() - interval '2 hours' where id = %s", (forever,))
        conn.execute("update conversations set updated_at = now() - interval '5 days' where id = %s", (month,))
        s.put_preferences(retention="none")
    day = timedelta(hours=24)
    expires, updated = expiry_of(booked, forever)
    assert expires == updated + day
    expires, updated = expiry_of(booked, month)
    assert expires == updated + day  # 5 days idle is already past the 24 h rule
    expires, updated = expiry_of(booked, recent)
    assert abs((expires - updated) - day) < timedelta(seconds=5)


def test_shortening_retention_to_thirty_days_never_extends_and_caps_forever(booked):
    forever, soon = uuid.uuid4(), uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_conversation(forever, MESSAGES, "forever")
        s.save_conversation(soon, MESSAGES, "none")
        conn.execute("update conversations set updated_at = now() - interval '10 days' where id = %s", (forever,))
    soon_before = expiry_of(booked, soon)[0]
    with db.user_tx(booked) as conn:
        Store(conn, booked).put_preferences(retention="30d")
    expires, updated = expiry_of(booked, forever)
    assert expires == updated + timedelta(days=30)
    assert expiry_of(booked, soon)[0] == soon_before  # 24 h stays 24 h


def test_lengthening_retention_leaves_the_conversations_as_they_are(booked):
    month, short = uuid.uuid4(), uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_conversation(month, MESSAGES, "30d")
        s.save_conversation(short, MESSAGES, "none")
    before = (expiry_of(booked, month), expiry_of(booked, short))
    with db.user_tx(booked) as conn:
        Store(conn, booked).put_preferences(retention="forever")
    assert (expiry_of(booked, month), expiry_of(booked, short)) == before
    with db.user_tx(booked) as conn:
        Store(conn, booked).put_preferences(assistant_enabled=True)  # other preferences touch nothing
    assert (expiry_of(booked, month), expiry_of(booked, short)) == before


def test_save_conversation_rejects_unknown_retention(booked):
    with db.user_tx(booked) as conn:
        with pytest.raises(ValueError):
            Store(conn, booked).save_conversation(uuid.uuid4(), MESSAGES, "week")


def test_close_conversation_deletes_only_under_none(booked):
    keep, drop = uuid.uuid4(), uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_conversation(keep, MESSAGES, "30d")
        s.put_preferences(retention="30d")
        s.close_conversation(keep)
        assert s.conversation(keep) is not None
        s.save_conversation(drop, MESSAGES, "none")
        s.put_preferences(retention="none")
        s.close_conversation(drop)
        assert s.conversation(drop) is None


def test_closing_a_conversation_removes_its_proposals(booked):
    cid = uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_conversation(cid, MESSAGES, "none")
        pid = s.add_proposal(cid, "toolu_1", "2026-01-01 * \"x\"\n", {"kind": "other"}, 0)
        s.close_conversation(cid)
        assert s.proposal(pid) is None


# --- proposals -----------------------------------------------------------------------------


ENTRY = '2026-03-02 * "WRLD buy"\n  Equity:Funding:Acme  -10 USD\n'


def test_proposal_round_trip(booked):
    cid = uuid.uuid4()
    summary = {"kind": "buy", "title": "Buy", "lines": ["10 WRLD"]}
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_conversation(cid, MESSAGES, "none")
        pid = s.add_proposal(cid, "toolu_9", ENTRY, summary, 3)
    with db.user_tx(booked) as conn:
        p = Store(conn, booked).proposal(pid)
    assert (p.id, p.conversation_id, p.tool_use_id) == (pid, cid, "toolu_9")
    assert (p.entry, p.summary, p.base_version, p.status) == (ENTRY, summary, 3, "pending")


def test_unknown_proposal_is_none(booked):
    with db.user_tx(booked) as conn:
        assert Store(conn, booked).proposal(uuid.uuid4()) is None


def test_add_proposal_without_a_book_raises_gone(user):
    with db.user_tx(user) as conn:
        with pytest.raises(Gone):
            Store(conn, user).add_proposal(uuid.uuid4(), "toolu_1", ENTRY, {}, 0)


def test_add_proposal_to_a_missing_or_foreign_conversation_raises_gone(booked):
    other = new_user()
    foreign = uuid.uuid4()
    with db.user_tx(other) as conn:
        o = Store(conn, other)
        o.create_book("empty")
        o.save_conversation(foreign, MESSAGES, "none")
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        with pytest.raises(Gone):
            s.add_proposal(uuid.uuid4(), "toolu_1", ENTRY, {}, 0)
        with pytest.raises(Gone):
            s.add_proposal(foreign, "toolu_1", ENTRY, {}, 0)


def test_proposal_settles_once(booked):
    cid = uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_conversation(cid, MESSAGES, "none")
        pid = s.add_proposal(cid, "toolu_1", ENTRY, {}, 0)
        assert s.settle_proposal(pid, to_status="recorded") is True
        assert s.settle_proposal(pid, to_status="discarded") is False
        assert s.proposal(pid).status == "recorded"
        assert s.settle_proposal(pid, from_status="recorded", to_status="conflict") is True
        assert s.proposal(pid).status == "conflict"


def test_settle_rejects_unknown_status(booked):
    with db.user_tx(booked) as conn:
        with pytest.raises(ValueError):
            Store(conn, booked).settle_proposal(uuid.uuid4(), to_status="approved")


# --- activity ------------------------------------------------------------------------------


def test_activity_newest_first_and_paged(user):
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        for i in range(5):
            s.log("chat", f"event {i}")
        newest = s.activity(limit=2)
        assert [a["description"] for a in newest] == ["event 4", "event 3"]
        assert set(newest[0]) == {"id", "at", "kind", "description"}
        older = s.activity(limit=10, before=newest[-1]["id"])
        assert [a["description"] for a in older] == ["event 2", "event 1", "event 0"]
        assert len(s.activity()) == 5


# --- encryption at rest --------------------------------------------------------------------


def test_ciphertext_in_the_table(user):
    cid = uuid.uuid4()
    with db.user_tx(user) as conn:
        s = Store(conn, user)
        base = s.create_book("empty").version
        s.save_journal('2026-03-02 * "WRLD buy"\n', base)
        s.put_settings({"note": "WRLD plan"})
        s.save_conversation(cid, [{"role": "user", "content": "WRLD?"}], "none")
        s.add_proposal(cid, "toolu_1", ENTRY, {"kind": "buy", "lines": ["10 WRLD"]}, 1)
    cells = [
        raw("select journal, data_key from books where user_id = %s", user)[0],
        raw("select document from settings where user_id = %s", user)[0],
        raw("select messages from conversations where user_id = %s", user)[0],
        raw("select entry, summary from proposals where user_id = %s", user)[0],
    ]
    for cell in (c for row in cells for c in row):
        assert "WRLD" not in cell
    journal, wrapped = cells[0]
    assert journal.startswith("v2.")
    assert cells[1][0].startswith("v2.") and cells[2][0].startswith("v2.") and cells[3][0].startswith("v2.")
    assert cells[3][1].startswith("v2.")
    assert wrapped.startswith("k1:")


def test_ciphertext_moved_to_another_user_fails(booked):
    other = new_user()
    with db.user_tx(other) as conn:
        Store(conn, other).create_book("empty")
    with db.user_tx(booked) as conn:
        Store(conn, booked).save_journal("; private\n", current_version(booked))
    # Even with the other user's own data key in place, the value stays bound to its owner.
    with db.admin_tx() as conn:
        journal = conn.execute("select journal from books where user_id = %s", (booked,)).fetchone()[0]
        conn.execute("update books set journal = %s where user_id = %s", (journal, other))
    with db.user_tx(other) as conn:
        with pytest.raises(crypt.Undecryptable):
            Store(conn, other).book()


def test_data_key_moved_to_another_user_decrypts_nothing_of_theirs(booked):
    other = new_user()
    with db.user_tx(other) as conn:
        Store(conn, other).create_book("empty")
    with db.user_tx(booked) as conn:
        Store(conn, booked).save_journal("; private\n", current_version(booked))
    with db.admin_tx() as conn:
        key, journal = conn.execute("select data_key, journal from books where user_id = %s", (booked,)).fetchone()
        conn.execute("update books set data_key = %s, journal = %s where user_id = %s", (key, journal, other))
    with db.user_tx(other) as conn:
        with pytest.raises(crypt.Undecryptable):
            Store(conn, other).book()


def test_users_do_not_see_each_others_data(booked):
    other = new_user()
    with db.user_tx(other) as conn:
        s = Store(conn, other)
        assert s.book() is None
        with pytest.raises(Gone):
            s.save_journal("; theirs\n", 0)
        assert s.settings() is None and s.activity() == []


def test_data_key_is_unwrapped_once_per_store(booked, monkeypatch):
    calls = []
    real = crypt.unwrap
    monkeypatch.setattr(crypt, "unwrap", lambda wrapped: calls.append(wrapped) or real(wrapped))
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.book()
        s.save_journal("; a\n", s.book().version)
        s.put_settings({"a": 1})
        s.settings()
    assert len(calls) == 1


# --- export --------------------------------------------------------------------------------


def test_export_is_plain_json(booked):
    import json

    cid = uuid.uuid4()
    with db.user_tx(booked) as conn:
        s = Store(conn, booked)
        s.save_journal("; mine\n", s.book().version)
        s.put_settings({"currency": "USD"})
        s.put_preferences(assistant_enabled=True, consent_version=1, consented_at=datetime.now(timezone.utc))
        s.save_conversation(cid, MESSAGES, "30d")
        s.log("chat", "a conversation started")
        out = s.export()
    assert set(out) == {"journal", "settings", "preferences", "conversations", "activity"}
    assert out["journal"] == "; mine\n"
    assert out["settings"] == {"currency": "USD"}
    assert out["preferences"]["assistant_enabled"] is True and out["preferences"]["retention"] == "none"
    assert [c["id"] for c in out["conversations"]] == [str(cid)]
    assert out["conversations"][0]["messages"] == MESSAGES
    assert out["activity"][0]["description"] == "a conversation started"
    assert json.loads(json.dumps(out)) == out


def test_export_of_an_empty_account(user):
    with db.user_tx(user) as conn:
        out = Store(conn, user).export()
    assert out["journal"] is None and out["settings"] is None
    assert out["conversations"] == [] and out["activity"] == []
    assert out["preferences"]["retention"] == "none"
