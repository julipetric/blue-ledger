"""One user's data in Postgres, encrypted before it is stored.

`Store` wraps the connection `backend.db.user_tx` yields, so row-level security already
limits every statement to the user's own rows; the explicit `user_id` conditions below state
the same scope in the SQL.

Rules this module keeps:

* The journal, the settings document, a conversation's messages and a proposal's entry and
  summary are encrypted with the user's data key before they reach the database, with associated data
  `crypt.aad(user_id, table, column)`. The data key is stored wrapped in `books.data_key`
  and unwrapped once per `Store`. `preferences` and `activity` hold no sensitive values and
  are stored as is; activity descriptions name categories, never values.
* Settings, conversations and proposals are encrypted under the key of the user's book. A
  user without a book row has nothing to protect and no key, so writing any of them raises
  `Gone`: the account flow creates the book first, and a deleted account is never
  recreated by a late write. Deleting the book destroys the key, so it deletes the settings,
  conversations and proposals encrypted under it in the same transaction, after waiting for
  every transaction that holds the key to finish.
* The journal changes only by compare-and-set on `books.version`: `save_journal` names the
  version it was based on and a single `UPDATE ... WHERE version = base` moves it, so two
  writers with the same base cannot both win. A new book starts at the current time in
  microseconds since the epoch, a value no earlier book of the user can have reached, so a
  writer holding a version from a deleted book never matches a recreated one. Validating the text is the caller's job
  (`scripts.vault.check_draft`).
* A proposal leaves `pending` once: `settle_proposal` is a compare-and-set on its status.
* Conversation expiry follows the retention setting: `none` keeps a conversation 24 hours
  after its last save, `30d` keeps it 30 days, `forever` never expires it. Choosing a shorter
  retention caps the conversations that exist in the same transaction (never extends one).
* `export` returns plain JSON types only: decrypted documents, ISO-8601 timestamps and
  string ids.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from backend import crypt
from scripts import vault

_RETENTION_TTL: dict[str, timedelta | None] = {
    "none": timedelta(hours=24),
    "30d": timedelta(days=30),
    "forever": None,
}
_PROPOSAL_STATUSES = ("pending", "recorded", "discarded", "conflict")
_PREFERENCE_FIELDS = (
    "assistant_enabled", "retention", "consent_version", "consented_at", "sandbox", "last_used_at",
)


class Exists(Exception):
    """The user already has a book."""


class Gone(Exception):
    """The user has no book (so no data key to store anything under) or no such conversation."""


class VersionConflict(Exception):
    """The book moved since the version a write was based on."""


@dataclass(frozen=True)
class Book:
    journal: str
    version: int
    kind: str


@dataclass(frozen=True)
class Preferences:
    assistant_enabled: bool = False
    retention: str = "none"
    consent_version: int | None = None
    consented_at: datetime | None = None
    sandbox: bool = False
    last_used_at: datetime | None = None


@dataclass(frozen=True)
class Conversation:
    id: uuid.UUID
    messages: list
    expires_at: datetime | None
    updated_at: datetime | None = None


@dataclass(frozen=True)
class Proposal:
    id: uuid.UUID
    conversation_id: uuid.UUID
    tool_use_id: str
    entry: str
    summary: dict
    base_version: int | None
    status: str
    created_at: datetime | None = field(default=None, compare=False)


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat() if moment is not None else None


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class Store:
    def __init__(self, conn: psycopg.Connection, user_id: uuid.UUID | str):
        self._conn = conn
        self.user_id = uuid.UUID(str(user_id))
        self._key: bytes | None = None

    # --- encryption --------------------------------------------------------------------

    def _data_key(self) -> bytes:
        """The user's data key, unwrapped on first use; `Gone` when there is no book row.

        The key row is locked `for key share` until the transaction ends: `delete_book` needs
        the stronger lock on that row, so it waits for every transaction that holds the key,
        and none of them can write ciphertext under a key that is destroyed beneath it. The
        lock does not block other writers of the book."""
        if self._key is None:
            row = self._conn.execute(
                "select data_key from books where user_id = %s for key share", (self.user_id,)
            ).fetchone()
            if row is None or row[0] is None:
                raise Gone("the account has no book")
            self._key = crypt.unwrap(row[0])
        return self._key

    def _seal(self, table: str, column: str, plaintext: str) -> str:
        return crypt.encrypt(self._data_key(), plaintext, crypt.aad(self.user_id, table, column))

    def _open(self, table: str, column: str, token: str) -> str:
        return crypt.decrypt(self._data_key(), token, crypt.aad(self.user_id, table, column))

    # --- the book ----------------------------------------------------------------------

    def book(self) -> Book | None:
        row = self._conn.execute(
            "select journal, version, kind from books where user_id = %s", (self.user_id,)
        ).fetchone()
        if row is None:
            return None
        journal = self._open("books", "journal", row[0]) if row[0] is not None else ""
        return Book(journal=journal, version=row[1], kind=row[2])

    def create_book(self, kind: str) -> Book:
        """A new book holding `vault.seed(kind)`, under a new data key, at a fresh starting version."""
        journal = vault.seed(kind)
        wrapped, key = crypt.new_data_key()
        row = self._conn.execute(
            "insert into books (user_id, data_key, kind, version)"
            " values (%s, %s, %s, (extract(epoch from clock_timestamp()) * 1000000)::bigint)"
            " on conflict (user_id) do nothing returning version",
            (self.user_id, wrapped, kind),
        ).fetchone()
        if row is None:
            raise Exists("the account already has a book")
        self._key = key
        token = self._seal("books", "journal", journal)
        self._conn.execute("update books set journal = %s where user_id = %s", (token, self.user_id))
        return Book(journal=journal, version=row[0], kind=kind)

    def save_journal(self, journal: str, base_version: int) -> int:
        """Replace the journal if the book is still at `base_version`; returns the new version."""
        token = self._seal("books", "journal", journal)
        row = self._conn.execute(
            "update books set journal = %s, version = version + 1, updated_at = now()"
            " where user_id = %s and version = %s returning version",
            (token, self.user_id, base_version),
        ).fetchone()
        if row is not None:
            return row[0]
        if self._conn.execute("select 1 from books where user_id = %s", (self.user_id,)).fetchone() is None:
            raise Gone("the account has no book")
        raise VersionConflict("the book changed since this version")

    def delete_book(self) -> None:
        """Delete the book and everything encrypted under its data key.

        The book row goes first: the delete waits there for the transactions that read the key
        (see `_data_key`) and then removes what they wrote."""
        for table in ("books", "proposals", "conversations", "settings"):
            self._conn.execute(f"delete from {table} where user_id = %s", (self.user_id,))
        self._key = None

    # --- settings ----------------------------------------------------------------------

    def settings(self) -> dict | None:
        row = self._conn.execute("select document from settings where user_id = %s", (self.user_id,)).fetchone()
        if row is None or row[0] is None:
            return None
        return json.loads(self._open("settings", "document", row[0]))

    def put_settings(self, doc: dict) -> None:
        token = self._seal("settings", "document", _json(doc))
        self._conn.execute(
            "insert into settings (user_id, document) values (%s, %s)"
            " on conflict (user_id) do update set document = excluded.document",
            (self.user_id, token),
        )

    # --- preferences -------------------------------------------------------------------

    def preferences(self) -> Preferences:
        row = self._conn.execute(
            f"select {', '.join(_PREFERENCE_FIELDS)} from preferences where user_id = %s", (self.user_id,)
        ).fetchone()
        return Preferences(*row) if row is not None else Preferences()

    def put_preferences(self, **fields: Any) -> Preferences:
        """Set the named preferences, creating the row with defaults for the rest."""
        unknown = set(fields) - set(_PREFERENCE_FIELDS)
        if unknown:
            raise ValueError(f"unknown preference: {', '.join(sorted(unknown))}")
        if "retention" in fields and fields["retention"] not in _RETENTION_TTL:
            raise ValueError(f"retention must be one of {tuple(_RETENTION_TTL)}")
        if fields:
            names = list(fields)
            self._conn.execute(
                f"insert into preferences (user_id, {', '.join(names)})"
                f" values (%s, {', '.join(['%s'] * len(names))})"
                f" on conflict (user_id) do update set {', '.join(f'{n} = excluded.{n}' for n in names)}",
                (self.user_id, *fields.values()),
            )
        if "retention" in fields and _RETENTION_TTL[fields["retention"]] is not None:
            self._conn.execute(
                "update conversations set expires_at = least(coalesce(expires_at, 'infinity'::timestamptz),"
                " updated_at + %s) where user_id = %s",
                (_RETENTION_TTL[fields["retention"]], self.user_id),
            )
        return self.preferences()

    def touch(self) -> None:
        """Record that the account was used just now."""
        self._conn.execute(
            "insert into preferences (user_id, last_used_at) values (%s, now())"
            " on conflict (user_id) do update set last_used_at = now()",
            (self.user_id,),
        )

    # --- conversations -----------------------------------------------------------------

    def _conversation(self, row) -> Conversation:
        messages = json.loads(self._open("conversations", "messages", row[1])) if row[1] is not None else []
        return Conversation(id=row[0], messages=messages, expires_at=row[2], updated_at=row[3])

    def conversation(self, id: uuid.UUID | str) -> Conversation | None:
        row = self._conn.execute(
            "select id, messages, expires_at, updated_at from conversations where id = %s and user_id = %s",
            (uuid.UUID(str(id)), self.user_id),
        ).fetchone()
        return self._conversation(row) if row is not None else None

    def list_conversations(self) -> list[Conversation]:
        """Every conversation of the user, most recently saved first."""
        rows = self._conn.execute(
            "select id, messages, expires_at, updated_at from conversations"
            " where user_id = %s order by updated_at desc, id",
            (self.user_id,),
        ).fetchall()
        return [self._conversation(row) for row in rows]

    def save_conversation(self, id: uuid.UUID | str, messages: list, retention: str) -> None:
        """Create or replace a conversation and set its expiry from `retention`."""
        if retention not in _RETENTION_TTL:
            raise ValueError(f"retention must be one of {tuple(_RETENTION_TTL)}")
        ttl = _RETENTION_TTL[retention]
        expires_at = datetime.now(timezone.utc) + ttl if ttl is not None else None
        token = self._seal("conversations", "messages", _json(messages))
        self._conn.execute(
            "insert into conversations (id, user_id, messages, expires_at) values (%s, %s, %s, %s)"
            " on conflict (id) do update set messages = excluded.messages, expires_at = excluded.expires_at,"
            " updated_at = now() where conversations.user_id = excluded.user_id",
            (uuid.UUID(str(id)), self.user_id, token, expires_at),
        )

    def close_conversation(self, id: uuid.UUID | str) -> None:
        """End a conversation: with retention `none` it is deleted, with its proposals."""
        if self.preferences().retention == "none":
            self._conn.execute(
                "delete from conversations where id = %s and user_id = %s", (uuid.UUID(str(id)), self.user_id)
            )

    # --- proposals ---------------------------------------------------------------------

    def add_proposal(
        self, conversation_id: uuid.UUID | str, tool_use_id: str, entry: str, summary: dict, base_version: int
    ) -> uuid.UUID:
        entry_token = self._seal("proposals", "entry", entry)
        summary_token = self._seal("proposals", "summary", _json(summary))
        owned = self._conn.execute(
            "select 1 from conversations where id = %s and user_id = %s",
            (uuid.UUID(str(conversation_id)), self.user_id),
        ).fetchone()
        if owned is None:
            raise Gone("no such conversation")
        row = self._conn.execute(
            "insert into proposals (conversation_id, user_id, tool_use_id, entry, summary, base_version)"
            " values (%s, %s, %s, %s, %s, %s) returning id",
            (uuid.UUID(str(conversation_id)), self.user_id, tool_use_id, entry_token, summary_token, base_version),
        ).fetchone()
        return row[0]

    def count_proposals(self, conversation_id: uuid.UUID | str) -> int:
        """How many proposals, in any status, the conversation has had."""
        row = self._conn.execute(
            "select count(*) from proposals where conversation_id = %s and user_id = %s",
            (uuid.UUID(str(conversation_id)), self.user_id),
        ).fetchone()
        return row[0]

    def proposal(self, id: uuid.UUID | str) -> Proposal | None:
        row = self._conn.execute(
            "select id, conversation_id, tool_use_id, entry, summary, base_version, status, created_at"
            " from proposals where id = %s and user_id = %s",
            (uuid.UUID(str(id)), self.user_id),
        ).fetchone()
        if row is None:
            return None
        entry = self._open("proposals", "entry", row[3]) if row[3] is not None else ""
        summary = json.loads(self._open("proposals", "summary", row[4])) if row[4] is not None else {}
        return Proposal(row[0], row[1], row[2], entry, summary, row[5], row[6], row[7])

    def settle_proposal(self, id: uuid.UUID | str, *, to_status: str, from_status: str = "pending") -> bool:
        """Move a proposal from `from_status` to `to_status`; False when it was not in `from_status`."""
        if to_status not in _PROPOSAL_STATUSES or from_status not in _PROPOSAL_STATUSES:
            raise ValueError(f"status must be one of {_PROPOSAL_STATUSES}")
        moved = self._conn.execute(
            "update proposals set status = %s where id = %s and user_id = %s and status = %s",
            (to_status, uuid.UUID(str(id)), self.user_id, from_status),
        )
        return moved.rowcount == 1

    # --- activity ----------------------------------------------------------------------

    def log(self, kind: str, description: str) -> int:
        """Add an activity entry; returns its id."""
        row = self._conn.execute(
            "insert into activity (user_id, kind, description) values (%s, %s, %s) returning id",
            (self.user_id, kind, description),
        ).fetchone()
        return row[0]

    def update_activity(self, id: int, description: str) -> None:
        """Replace the description of an entry of the user."""
        self._conn.execute(
            "update activity set description = %s where id = %s and user_id = %s",
            (description, id, self.user_id),
        )

    def activity(self, limit: int | None = 50, before: int | None = None) -> list[dict]:
        """Newest-first entries; `before` is an entry id and returns only older entries."""
        rows = self._conn.execute(
            "select id, at, kind, description from activity"
            " where user_id = %s and (%s::bigint is null or id < %s::bigint)"
            " order by id desc limit %s",
            (self.user_id, before, before, limit),
        ).fetchall()
        return [{"id": r[0], "at": _iso(r[1]), "kind": r[2], "description": r[3]} for r in rows]

    # --- export ------------------------------------------------------------------------

    def export(self) -> dict:
        """The user's journal, settings, preferences, conversations and activity, decrypted, as plain JSON types."""
        book = self.book()
        prefs = asdict(self.preferences())
        prefs["consented_at"] = _iso(prefs["consented_at"])
        prefs["last_used_at"] = _iso(prefs["last_used_at"])
        return {
            "journal": book.journal if book is not None else None,
            "settings": self.settings(),
            "preferences": prefs,
            "conversations": [
                {
                    "id": str(c.id),
                    "messages": c.messages,
                    "expires_at": _iso(c.expires_at),
                    "updated_at": _iso(c.updated_at),
                }
                for c in self.list_conversations()
            ],
            "activity": self.activity(limit=None),
        }
