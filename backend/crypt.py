"""Envelope encryption for data the server stores on a user's behalf.

Each user has a data key (32 random bytes). The key is stored only wrapped: AES-256-GCM
under a master key held in the environment, never in the database. Each stored value is
encrypted on its own under the user's data key, so a database dump alone reveals nothing.

Rules this module keeps:

* `DATA_MASTER_KEY` is `"<kid>:<base64 of 32 bytes>[,<kid>:<base64>...]"`. The first entry
  wraps new data keys; every entry can unwrap, which is how the master key rotates: add a new
  first entry, keep the old ones until every wrapped key has been re-wrapped. A kid is
  letters, digits, `_` or `-`, and appears once.
* The master key is read from the environment on each call. A missing or malformed value
  raises `RuntimeError`: encryption never proceeds with a default or a weak key.
* A wrapped data key is `"<kid>:" + base64url(nonce || ciphertext)`, so it names the master
  key that wrapped it. It is sealed with associated data `"datakey"`.
* An encrypted value is `"v2." + base64url(nonce || ciphertext)` with a fresh random 12-byte
  nonce per encryption. Its associated data is `"{user_id}:{table}:{column}"` (see `aad`),
  which binds a value to its owner and its place: moving a value to another row, column or
  user makes it undecryptable.
* Every failure to open a token or a wrapped key (wrong key, wrong associated data,
  tampering, malformed text, unknown kid) is `Undecryptable`, with a fixed message that
  never includes the input.
"""

from __future__ import annotations

import base64
import binascii
import os
import re

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_NONCE_BYTES = 12
_KEY_BYTES = 32
_TOKEN_PREFIX = "v2."
_DATAKEY_AAD = b"datakey"
_KID = re.compile(r"[A-Za-z0-9_-]+")


class Undecryptable(Exception):
    """A token or wrapped key could not be opened."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(text: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _master_keys() -> list[tuple[str, bytes]]:
    raw = os.environ.get("DATA_MASTER_KEY", "")
    entries: list[tuple[str, bytes]] = []
    for part in raw.split(","):
        kid, sep, b64 = part.partition(":")
        try:
            key = base64.b64decode(b64, validate=True) if sep else b""
        except (binascii.Error, ValueError):
            key = b""
        if not _KID.fullmatch(kid) or len(key) != _KEY_BYTES:
            raise RuntimeError(
                "DATA_MASTER_KEY must be '<kid>:<base64 of 32 bytes>' entries separated by commas"
            )
        entries.append((kid, key))
    if len({kid for kid, _ in entries}) != len(entries):
        raise RuntimeError("DATA_MASTER_KEY lists the same key id twice")
    return entries


def _seal(key: bytes, plaintext: bytes, aad: bytes) -> str:
    nonce = os.urandom(_NONCE_BYTES)
    return _b64e(nonce + AESGCM(key).encrypt(nonce, plaintext, aad))


def _open(key: bytes, blob: str, aad: bytes) -> bytes:
    try:
        raw = _b64d(blob)
        if len(raw) <= _NONCE_BYTES:
            raise ValueError("too short")
        return AESGCM(key).decrypt(raw[:_NONCE_BYTES], raw[_NONCE_BYTES:], aad)
    except (ValueError, InvalidTag):
        raise Undecryptable("value could not be decrypted") from None


def new_data_key() -> tuple[str, bytes]:
    """A fresh data key and its wrapped form, sealed under the first master key."""
    kid, master = _master_keys()[0]
    key = os.urandom(_KEY_BYTES)
    return f"{kid}:{_seal(master, key, _DATAKEY_AAD)}", key


def wrap(key: bytes) -> str:
    """`key` sealed under the first master key, in the form `new_data_key` returns."""
    kid, master = _master_keys()[0]
    return f"{kid}:{_seal(master, key, _DATAKEY_AAD)}"


def current_kid(wrapped: str) -> str:
    """The id of the master key `wrapped` names (empty for text with no id)."""
    return wrapped.partition(":")[0]


def first_kid() -> str:
    """The id of the master key that wraps new data keys."""
    return _master_keys()[0][0]


def unwrap(wrapped: str) -> bytes:
    """The data key inside `wrapped`, opened with the master key it names."""
    keys = _master_keys()
    kid, _, blob = wrapped.partition(":")
    master = next((k for i, k in keys if i == kid), None)
    if master is None:
        raise Undecryptable("value could not be decrypted")
    key = _open(master, blob, _DATAKEY_AAD)
    if len(key) != _KEY_BYTES:
        raise Undecryptable("value could not be decrypted")
    return key


def aad(user_id, table: str, column: str) -> str:
    """Associated data that ties a value to its owner, table and column."""
    return f"{user_id}:{table}:{column}"


def encrypt(key: bytes, plaintext: str, aad: str) -> str:
    return _TOKEN_PREFIX + _seal(key, plaintext.encode("utf-8"), aad.encode("utf-8"))


def decrypt(key: bytes, token: str, aad: str) -> str:
    if not token.startswith(_TOKEN_PREFIX):
        raise Undecryptable("value could not be decrypted")
    try:
        return _open(key, token[len(_TOKEN_PREFIX):], aad.encode("utf-8")).decode("utf-8")
    except UnicodeDecodeError:
        raise Undecryptable("value could not be decrypted") from None
