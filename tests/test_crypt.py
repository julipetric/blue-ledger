"""Envelope encryption: per-value AES-256-GCM under per-user data keys wrapped by the master key."""

import base64
import os

import pytest

from backend import crypt


def _master(*kids: str) -> str:
    return ",".join(f"{k}:{base64.b64encode(os.urandom(32)).decode()}" for k in kids)


@pytest.fixture(autouse=True)
def master_key(monkeypatch):
    monkeypatch.setenv("DATA_MASTER_KEY", _master("k1"))


def test_round_trip():
    wrapped, key = crypt.new_data_key()
    assert crypt.unwrap(wrapped) == key
    ad = crypt.aad("u1", "chat_messages", "content")
    token = crypt.encrypt(key, "hello, ledger", ad)
    assert token.startswith("v2.")
    assert crypt.decrypt(key, token, ad) == "hello, ledger"


def test_wrong_aad_fails():
    _, key = crypt.new_data_key()
    token = crypt.encrypt(key, "secret", crypt.aad("u1", "chat_messages", "content"))
    with pytest.raises(crypt.Undecryptable):
        crypt.decrypt(key, token, crypt.aad("u2", "chat_messages", "content"))
    with pytest.raises(crypt.Undecryptable):
        crypt.decrypt(key, token, crypt.aad("u1", "chat_messages", "title"))


def test_tampered_token_fails():
    _, key = crypt.new_data_key()
    ad = crypt.aad("u1", "t", "c")
    token = crypt.encrypt(key, "secret", ad)
    raw = bytearray(base64.urlsafe_b64decode(token[3:] + "=" * (-len(token[3:]) % 4)))
    raw[-1] ^= 1
    tampered = "v2." + base64.urlsafe_b64encode(bytes(raw)).decode().rstrip("=")
    with pytest.raises(crypt.Undecryptable):
        crypt.decrypt(key, tampered, ad)
    for bad in ("", "v2.", "v1.abcd", "v2.!!!", "garbage"):
        with pytest.raises(crypt.Undecryptable):
            crypt.decrypt(key, bad, ad)


def test_wrong_key_fails():
    _, key = crypt.new_data_key()
    _, other = crypt.new_data_key()
    ad = crypt.aad("u1", "t", "c")
    with pytest.raises(crypt.Undecryptable):
        crypt.decrypt(other, crypt.encrypt(key, "secret", ad), ad)


def test_rotation_keeps_old_keys_readable(monkeypatch):
    first = _master("k1")
    monkeypatch.setenv("DATA_MASTER_KEY", first)
    wrapped_old, key_old = crypt.new_data_key()
    assert wrapped_old.startswith("k1:")

    k2 = _master("k2")
    monkeypatch.setenv("DATA_MASTER_KEY", f"{k2},{first}")
    assert crypt.unwrap(wrapped_old) == key_old
    wrapped_new, key_new = crypt.new_data_key()
    assert wrapped_new.startswith("k2:")
    assert crypt.unwrap(wrapped_new) == key_new


def test_unwrap_with_unknown_or_tampered_wrapped_key_fails(monkeypatch):
    wrapped, _ = crypt.new_data_key()
    monkeypatch.setenv("DATA_MASTER_KEY", _master("k1"))
    with pytest.raises(crypt.Undecryptable):
        crypt.unwrap(wrapped)
    monkeypatch.setenv("DATA_MASTER_KEY", _master("k9"))
    with pytest.raises(crypt.Undecryptable):
        crypt.unwrap(wrapped)
    with pytest.raises(crypt.Undecryptable):
        crypt.unwrap("no-separator")


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "k1",
        "k1:",
        ":" + base64.b64encode(os.urandom(32)).decode(),
        "k1:not base64!!",
        "k1:" + base64.b64encode(os.urandom(16)).decode(),
        "k1:" + base64.b64encode(os.urandom(32)).decode() + ",",
        "k1:" + base64.b64encode(os.urandom(32)).decode() + ",k1:" + base64.b64encode(os.urandom(32)).decode(),
    ],
)
def test_missing_or_malformed_master_key_raises_runtime_error(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("DATA_MASTER_KEY", raising=False)
    else:
        monkeypatch.setenv("DATA_MASTER_KEY", value)
    with pytest.raises(RuntimeError):
        crypt.new_data_key()
    with pytest.raises(RuntimeError):
        crypt.unwrap("k1:AAAA")


def test_nonce_differs_between_encryptions():
    _, key = crypt.new_data_key()
    ad = crypt.aad("u1", "t", "c")
    assert crypt.encrypt(key, "same", ad) != crypt.encrypt(key, "same", ad)


def test_aad_format():
    assert crypt.aad("u1", "chat_messages", "content") == "u1:chat_messages:content"
    assert crypt.aad(7, "t", "c") == "7:t:c"
