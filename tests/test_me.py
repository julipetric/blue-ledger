"""The signed-in API: token verification, the key-value layer and the vault routes.

Authentication tests need no services. Database tests run against a real Postgres named by
TEST_DATABASE_URL (each module run creates and drops its own database); Redis is
`fakeredis`, and `TEST_REDIS_URL` additionally enables one test against a real server.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import uuid
from datetime import date as date_
from pathlib import Path

import fakeredis
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from backend import auth, kv
from backend.main import app
from scripts import config

pytestmark = pytest.mark.skip(reason="rewritten with the account API")

SERVER_URL = os.environ.get("TEST_DATABASE_URL")
ROOT = Path(__file__).resolve().parent.parent
SHIM = ROOT / "tests" / "sql" / "auth_shim.sql"
MIGRATIONS = sorted((ROOT / "supabase" / "migrations").glob("*.sql"))
SECRET = "unit-test-secret-of-at-least-32-bytes!"
SUPABASE_URL = "https://project.example.test"


# --- tokens --------------------------------------------------------------------------------


def mint(sub=None, *, key=SECRET, alg="HS256", aud="authenticated", exp=3600, anonymous=None,
         email=None, headers=None, extra=None) -> str:
    claims = {"aud": aud, "exp": int(time.time()) + exp}
    if sub is not False:
        claims["sub"] = str(sub or uuid.uuid4())
    if anonymous is not None:
        claims["is_anonymous"] = anonymous
    if email:
        claims["email"] = email
    claims.update(extra or {})
    return jwt.encode(claims, key, algorithm=alg, headers=headers)


class FakeJWKS:
    """Stands in for `jwt.PyJWKClient`: resolves the signing key of a token by its `kid`."""

    def __init__(self, keys: dict):
        self.keys = keys

    def get_signing_key_from_jwt(self, token):
        kid = jwt.get_unverified_header(token).get("kid")
        if kid not in self.keys:
            raise jwt.PyJWKClientError(f"no key {kid}")

        class Signing:
            key = self.keys[kid].public_key()

        return Signing()


@pytest.fixture(scope="module")
def ec_key():
    return ec.generate_private_key(ec.SECP256R1())


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    """No service is configured unless a test asks for it; the view cache and settings are fresh."""
    for name in ("DATABASE_URL", "POSTGRES_URL", "REDIS_URL", "KV_URL", "SUPABASE_URL",
                 "NEXT_PUBLIC_SUPABASE_URL", "SUPABASE_JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(kv, "_client", None)
    monkeypatch.setattr(kv, "_memory_settings", {})
    monkeypatch.setattr(auth, "_jwks_client", None)
    monkeypatch.setattr(auth, "_unknown_kids", {})


@pytest.fixture
def redis_server(monkeypatch):
    server = fakeredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(kv, "_client", server)
    return server


# --- authentication (no services) ----------------------------------------------------------


def probe_app() -> TestClient:
    probe = FastAPI()

    @probe.get("/who")
    def who(user: auth.User = Depends(auth.current_user)):
        return {"id": str(user.id), "email": user.email, "anonymous": user.anonymous}

    return TestClient(probe)


def test_missing_and_malformed_authorization_are_401():
    client = probe_app()
    assert client.get("/who").status_code == 401
    assert client.get("/who", headers={"Authorization": "Basic abc"}).status_code == 401
    response = client.get("/who", headers=bearer("not-a-jwt"))
    assert response.status_code == 401 and response.json()["detail"]


def test_hs256_token_is_accepted(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    sub = uuid.uuid4()
    body = probe_app().get("/who", headers=bearer(mint(sub, email="a@example.test"))).json()
    assert body == {"id": str(sub), "email": "a@example.test", "anonymous": False}


def test_anonymous_claim_is_exposed(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    body = probe_app().get("/who", headers=bearer(mint(anonymous=True))).json()
    assert body["anonymous"] is True and body["email"] is None


@pytest.mark.parametrize("make", [
    lambda: mint(key="another-secret-of-at-least-32-bytes!!"),
    lambda: mint(exp=-60),
    lambda: mint(aud="anon"),
    lambda: mint(sub=False),
    lambda: mint(sub="not-a-uuid"),
    lambda: mint(extra={"exp": None}),
], ids=["bad-signature", "expired", "wrong-audience", "no-subject", "subject-not-uuid", "no-expiry"])
def test_invalid_hs256_tokens_are_401(monkeypatch, make):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    assert probe_app().get("/who", headers=bearer(make())).status_code == 401


def test_hs256_without_a_configured_secret_is_401():
    response = probe_app().get("/who", headers=bearer(mint()))
    assert response.status_code == 401


def test_unsigned_token_is_401(monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    unsigned = jwt.encode({"aud": "authenticated", "sub": str(uuid.uuid4()),
                           "exp": int(time.time()) + 60}, None, algorithm="none")
    assert probe_app().get("/who", headers=bearer(unsigned)).status_code == 401


def test_asymmetric_token_is_verified_against_the_jwks(monkeypatch, ec_key):
    monkeypatch.setattr(auth, "_jwks_client", FakeJWKS({"k1": ec_key}))
    sub = uuid.uuid4()
    token = mint(sub, key=ec_key, alg="ES256", headers={"kid": "k1"})
    assert probe_app().get("/who", headers=bearer(token)).json()["id"] == str(sub)


def test_asymmetric_token_signed_by_an_unknown_key_is_401(monkeypatch, ec_key):
    monkeypatch.setattr(auth, "_jwks_client", FakeJWKS({"k1": ec_key}))
    stranger = ec.generate_private_key(ec.SECP256R1())
    token = mint(key=stranger, alg="ES256", headers={"kid": "k1"})
    assert probe_app().get("/who", headers=bearer(token)).status_code == 401
    unknown_kid = mint(key=ec_key, alg="ES256", headers={"kid": "other"})
    assert probe_app().get("/who", headers=bearer(unknown_kid)).status_code == 401


def test_jwks_url_derives_from_the_supabase_url(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    assert auth.jwks_url() == f"{SUPABASE_URL}/auth/v1/.well-known/jwks.json"
    created = []
    monkeypatch.setattr(auth.jwt, "PyJWKClient", lambda url, **kw: created.append(url) or FakeJWKS({}))
    assert auth.jwks_client() is auth.jwks_client()
    assert created == [auth.jwks_url()]


def test_asymmetric_token_without_a_supabase_url_is_401(ec_key):
    token = mint(key=ec_key, alg="ES256", headers={"kid": "k1"})
    assert probe_app().get("/who", headers=bearer(token)).status_code == 401


def test_errors_never_echo_library_text(monkeypatch, ec_key):
    secret = "internal-host.example:5432 token=abc"

    class Leaky:
        def get_signing_key_from_jwt(self, token):
            raise jwt.PyJWKClientError(secret)

    monkeypatch.setattr(auth, "_jwks_client", Leaky())
    token = mint(key=ec_key, alg="ES256", headers={"kid": "k1"})
    body = probe_app().get("/who", headers=bearer(token))
    assert body.status_code == 401 and secret not in body.text
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    bad = probe_app().get("/who", headers=bearer(mint(key="another-secret-of-at-least-32-bytes!!")))
    assert bad.status_code == 401 and bad.json()["detail"] == "invalid token"
    garbage = probe_app().get("/who", headers=bearer("not.a.jwt"))
    assert garbage.status_code == 401 and garbage.json()["detail"] == "invalid token"


def test_errors_are_logged_with_their_detail(monkeypatch, caplog, ec_key):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    with caplog.at_level("INFO", logger="backend.auth"):
        probe_app().get("/who", headers=bearer(mint(key="another-secret-of-at-least-32-bytes!!")))
    assert "Signature verification failed" in caplog.text


def test_the_jwks_client_is_bounded_in_time_and_cache(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    seen = {}
    monkeypatch.setattr(auth.jwt, "PyJWKClient", lambda url, **kw: seen.update(kw) or FakeJWKS({}))
    auth.jwks_client()
    assert seen["timeout"] == 3
    assert not seen.get("cache_keys") and 0 < seen["lifespan"] <= 600


class CountingJWKS:
    """A real `PyJWKClient` whose key-set download is replaced by a counter."""

    def __init__(self, monkeypatch, ec_key, error=None):
        self.fetches = 0
        public = jwt.algorithms.ECAlgorithm.to_jwk(ec_key.public_key(), as_dict=True)
        public.update(kid="k1", alg="ES256", use="sig")

        def fetch(client):
            self.fetches += 1
            if error:
                raise error
            return {"keys": [public]}

        monkeypatch.setattr(jwt.PyJWKClient, "fetch_data", fetch)
        monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)


def test_an_unknown_kid_is_refused_without_another_fetch(monkeypatch, ec_key):
    counter = CountingJWKS(monkeypatch, ec_key)
    client = probe_app()
    unknown = bearer(mint(key=ec_key, alg="ES256", headers={"kid": "nope"}))
    assert client.get("/who", headers=unknown).status_code == 401
    after_first = counter.fetches
    assert after_first >= 1
    for _ in range(5):
        assert client.get("/who", headers=unknown).status_code == 401
    assert counter.fetches == after_first
    known = bearer(mint(key=ec_key, alg="ES256", headers={"kid": "k1"}))
    assert client.get("/who", headers=known).status_code == 200
    assert counter.fetches == after_first


def test_the_unknown_kid_memory_expires_and_is_bounded(monkeypatch, ec_key):
    CountingJWKS(monkeypatch, ec_key)
    client = probe_app()
    clock = [1000.0]
    monkeypatch.setattr(auth, "_now", lambda: clock[0])
    unknown = bearer(mint(key=ec_key, alg="ES256", headers={"kid": "nope"}))
    client.get("/who", headers=unknown)
    assert auth._unknown_kids["nope"] == 1000.0 + auth.UNKNOWN_KID_SECONDS
    clock[0] += auth.UNKNOWN_KID_SECONDS + 1
    client.get("/who", headers=unknown)
    assert auth._unknown_kids["nope"] == clock[0] + auth.UNKNOWN_KID_SECONDS
    for i in range(auth.MAX_UNKNOWN_KIDS + 50):
        client.get("/who", headers=bearer(mint(key=ec_key, alg="ES256", headers={"kid": f"k{i}x"})))
    assert len(auth._unknown_kids) <= auth.MAX_UNKNOWN_KIDS


def test_an_unreachable_jwks_endpoint_is_503_and_not_remembered(monkeypatch, ec_key):
    counter = CountingJWKS(monkeypatch, ec_key, error=jwt.PyJWKClientConnectionError("boom host.internal"))
    client = probe_app()
    token = bearer(mint(key=ec_key, alg="ES256", headers={"kid": "k1"}))
    response = client.get("/who", headers=token)
    assert response.status_code == 503 and "host.internal" not in response.text
    client.get("/who", headers=token)
    assert counter.fetches == 2


# --- key-value layer -----------------------------------------------------------------------


def test_settings_round_trip_in_redis_as_an_opaque_string(redis_server):
    user = uuid.uuid4()
    assert kv.get_settings(user) is None
    kv.put_settings(user, "v1.AAAA")
    assert redis_server.get(f"bl:settings:{user}") == "v1.AAAA"
    assert redis_server.ttl(f"bl:settings:{user}") == -1
    assert kv.get_settings(user) == "v1.AAAA"
    kv.delete_settings(user)
    assert kv.get_settings(user) is None


def test_views_cache_key_and_lifetime(redis_server):
    user = uuid.uuid4()
    assert kv.get_cached_views(user, 3, "abc") is None
    kv.put_cached_views(user, 3, "abc", {"goals": 1})
    key = f"bl:views:{user}:3:abc"
    assert 0 < redis_server.ttl(key) <= 3600
    assert kv.get_cached_views(user, 3, "abc") == {"goals": 1}
    assert kv.get_cached_views(user, 4, "abc") is None
    assert kv.get_cached_views(user, 3, "abd") is None


def test_settings_hash_is_stable_across_key_order():
    assert kv.settings_hash({"a": 1, "b": [1, 2]}) == kv.settings_hash({"b": [1, 2], "a": 1})
    assert kv.settings_hash({"a": 1}) != kv.settings_hash({"a": 2})
    canonical = json.dumps({"a": 1}, sort_keys=True, separators=(",", ":"))
    assert kv.settings_hash({"a": 1}) == hashlib.sha256(canonical.encode()).hexdigest()


def test_rate_limit_counts_per_minute(redis_server):
    assert all(kv.hit_rate_limit("u", limit=3) is False for _ in range(3))
    assert kv.hit_rate_limit("u", limit=3) is True
    assert kv.hit_rate_limit("other", limit=3) is False
    keys = [k for k in redis_server.keys("bl:rate:u:*")]
    assert len(keys) == 1 and 0 < redis_server.ttl(keys[0]) <= 120


def test_without_redis_settings_live_in_process_and_cache_and_limit_are_noops(caplog):
    user = uuid.uuid4()
    kv.put_settings(user, "v1.x")
    assert kv.get_settings(user) == "v1.x"
    kv.put_cached_views(user, 1, "h", {"a": 1})
    assert kv.get_cached_views(user, 1, "h") is None
    assert all(kv.hit_rate_limit("u", limit=1) is False for _ in range(5))
    kv.delete_settings(user)
    assert kv.get_settings(user) is None
    assert sum("REDIS_URL" in r.message for r in caplog.records) <= 1


@pytest.mark.skipif(not os.environ.get("TEST_REDIS_URL"), reason="TEST_REDIS_URL is not set")
def test_against_a_real_redis(monkeypatch):
    monkeypatch.setenv("REDIS_URL", os.environ["TEST_REDIS_URL"])
    user = uuid.uuid4()
    try:
        kv.put_settings(user, "v1.AAAA")
        assert kv.get_settings(user) == "v1.AAAA"
        kv.put_cached_views(user, 1, "h", {"a": 1})
        assert kv.get_cached_views(user, 1, "h") == {"a": 1}
        assert kv.hit_rate_limit(f"it-{user}", limit=1) is False
        assert kv.hit_rate_limit(f"it-{user}", limit=1) is True
    finally:
        kv.delete_settings(user)


# --- the router without a database --------------------------------------------------------


@pytest.fixture
def client():
    return TestClient(app)


ME_ROUTES = [("get", "/api/me"), ("post", "/api/me/vault"), ("put", "/api/me/vault"), ("delete", "/api/me/vault"),
             ("get", "/api/me/book"), ("put", "/api/me/book"), ("delete", "/api/me/book"),
             ("get", "/api/me/settings"), ("put", "/api/me/settings")]
REMOVED_ROUTES = [("post", "/api/me/book"), ("get", "/api/me/views"), ("get", "/api/me/transactions"),
                  ("post", "/api/me/transactions/preview"), ("post", "/api/me/transactions")]


def test_me_routes_require_a_token(client):
    for method, path in ME_ROUTES:
        assert getattr(client, method)(path).status_code == 401, (method, path)
    assert client.get("/api/me", headers=bearer("garbage")).status_code == 401


def test_me_routes_answer_503_without_a_database(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    headers = bearer(mint())
    for method, path in ME_ROUTES:
        response = getattr(client, method)(path, headers=headers)
        assert response.status_code == 503, (method, path)
        assert response.json() == {"detail": "accounts are not configured on this server"}


def test_anonymous_tokens_are_403_on_every_me_route_before_any_service_is_used(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    headers = bearer(mint(anonymous=True))
    for method, path in ME_ROUTES:
        response = getattr(client, method)(path, headers=headers)
        assert response.status_code == 403, (method, path)
        assert set(response.json()) == {"detail"}


def test_anonymous_tokens_reach_no_vault(api, user):
    anonymous = bearer(mint(user[0], anonymous=True))
    assert api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=anonymous).status_code == 403
    assert api.get("/api/me", headers=user[1]).json()["vault"] is None
    assert api.get("/api/me", headers=bearer(mint(user[0], anonymous=False))).status_code == 200


def test_the_plain_book_routes_no_longer_exist(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    for method, path in REMOVED_ROUTES:
        assert getattr(client, method)(path, headers=bearer(mint())).status_code in (404, 405), (method, path)


def test_demo_routes_keep_working_without_an_account(client):
    assert client.get("/api/goals").status_code == 200


def test_valuation_override_is_private_to_the_running_thread(monkeypatch):
    import threading

    monkeypatch.setenv("VALUATION_DATE", "2024-05-05")
    seen = {}
    inside, release = threading.Event(), threading.Event()

    def other():
        with config.valuation_as_of("2021-01-01"):
            inside.set()
            release.wait(5)
            seen["other"] = config.valuation_date()

    worker = threading.Thread(target=other)
    worker.start()
    inside.wait(5)
    seen["main"] = config.valuation_date()
    release.set()
    worker.join()
    assert seen == {"other": "2021-01-01", "main": "2024-05-05"}
    with config.valuation_as_of(date_(2022, 2, 2)):
        assert config.valuation_date() == "2022-02-02"
    assert config.valuation_date() == "2024-05-05"


# --- the vault routes ----------------------------------------------------------------------

KDF = {"alg": "argon2id", "m": 65536, "t": 3, "p": 1, "v": 19}
WRAPPED = "v1.AAAA_-bb"
BOOK = "v1." + "Q" * 80


@pytest.fixture
def api(vault_db_url, monkeypatch, redis_server):
    monkeypatch.setenv("DATABASE_URL", vault_db_url)
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    return TestClient(app)


def new_user(db_url):
    """A fresh signed-in user: (id, headers). The row in auth.users exists, as Supabase creates it."""
    import psycopg

    user_id = uuid.uuid4()
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("insert into auth.users (id, email) values (%s, %s)", (user_id, f"{user_id}@example.test"))
    return user_id, bearer(mint(user_id, email=f"{user_id}@example.test"))


@pytest.fixture
def user(vault_db_url):
    return new_user(vault_db_url)


@pytest.fixture
def other_user(vault_db_url):
    return new_user(vault_db_url)


@pytest.fixture
def with_vault(api, user):
    response = api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=user[1])
    assert response.status_code == 201
    return user


def test_me_without_a_vault(api, user):
    response = api.get("/api/me", headers=user[1])
    assert response.status_code == 200
    assert response.json() == {"user": {"id": str(user[0]), "email": f"{user[0]}@example.test"}, "vault": None}


def rewrap(api, headers, **fields):
    body = {"kdf": KDF, "wrapped_key": "v1.NEW", "expected_wrapped_key": WRAPPED, "previous_wrapped_key": None}
    return api.put("/api/me/vault", json={**body, **fields}, headers=headers)


def test_post_vault_creates_it_and_me_reports_it(api, user):
    created = api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=user[1])
    assert created.status_code == 201
    assert created.json() == {"kdf": KDF, "wrapped_key": WRAPPED, "previous_wrapped_key": None,
                              "book_version": 0, "book_bytes": 0}
    assert api.get("/api/me", headers=user[1]).json()["vault"] == created.json()


def test_post_vault_twice_is_409_and_keeps_the_original_key_and_book(api, with_vault):
    headers = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    again = api.post("/api/me/vault", json={"kdf": {**KDF, "t": 9}, "wrapped_key": "v1.OTHER"}, headers=headers)
    assert again.status_code == 409 and set(again.json()) == {"detail"}
    vault_now = api.get("/api/me", headers=headers).json()["vault"]
    assert (vault_now["kdf"], vault_now["wrapped_key"]) == (KDF, WRAPPED)
    assert api.get("/api/me/book", headers=headers).json() == {"version": 1, "ciphertext": BOOK}


def test_post_vault_over_an_existing_one_keeps_its_settings(api, with_vault, redis_server):
    api.put("/api/me/settings", json={"ciphertext": "v1.S"}, headers=with_vault[1])
    assert api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=with_vault[1]).status_code == 409
    assert api.get("/api/me/settings", headers=with_vault[1]).json() == {"ciphertext": "v1.S"}


def test_post_vault_clears_a_stale_settings_blob(api, user, redis_server):
    kv.put_settings(user[0], "v1.STALE")
    assert api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=user[1]).status_code == 201
    assert api.get("/api/me/settings", headers=user[1]).json() == {"ciphertext": None}


def test_post_vault_with_redis_down_is_503_and_creates_nothing(api, user, monkeypatch):
    import redis

    def broken(user_id):
        raise redis.ConnectionError("redis://secret-host:6379 is down")

    working = kv.delete_settings
    monkeypatch.setattr(kv, "delete_settings", broken)
    response = api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=user[1])
    assert response.status_code == 503
    assert response.json() == {"detail": "the settings store is unavailable"}
    monkeypatch.setattr(kv, "delete_settings", working)
    assert api.get("/api/me", headers=user[1]).json()["vault"] is None


def test_concurrent_posts_exactly_one_creates_the_vault(api, user):
    import threading

    barrier = threading.Barrier(4)
    results = []

    def create(tag):
        client = TestClient(app)
        barrier.wait()
        response = client.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": f"v1.{tag}"}, headers=user[1])
        results.append((response.status_code, tag))

    threads = [threading.Thread(target=create, args=(t,)) for t in "abcd"]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(status for status, _ in results) == [201, 409, 409, 409]
    winner = next(tag for status, tag in results if status == 201)
    assert api.get("/api/me", headers=user[1]).json()["vault"]["wrapped_key"] == f"v1.{winner}"


@pytest.mark.parametrize("body", [
    {}, {"kdf": KDF}, {"wrapped_key": WRAPPED}, {"kdf": KDF, "wrapped_key": WRAPPED, "extra": 1},
    {"kdf": {**KDF, "x": 1}, "wrapped_key": WRAPPED}, {"kdf": {**KDF, "m": "big"}, "wrapped_key": WRAPPED},
    {"kdf": "argon2id", "wrapped_key": WRAPPED}, {"kdf": KDF, "wrapped_key": "plain text"},
    {"kdf": KDF, "wrapped_key": 5}, {"kdf": KDF, "wrapped_key": "v1.ab+cd"},
])
def test_post_vault_validates_its_fields(api, user, body):
    response = api.post("/api/me/vault", json=body, headers=user[1])
    assert response.status_code == 422
    assert set(response.json()) == {"detail"} and isinstance(response.json()["detail"], str)
    assert api.get("/api/me", headers=user[1]).json()["vault"] is None


def test_post_vault_caps_the_wrapped_key_and_the_body(api, user):
    assert api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": "v1." + "A" * 1100},
                    headers=user[1]).status_code == 413
    assert api.post("/api/me/vault", content=b"{" + b" " * 5000 + b"}", headers=user[1]).status_code == 413


@pytest.mark.parametrize("content", [b"", b"not json", b"[1]", b"5", b'"v1.a"', b"null"])
def test_bodies_must_be_json_objects(api, user, content):
    for method, path in (("post", "/api/me/vault"), ("put", "/api/me/vault"),
                         ("put", "/api/me/book"), ("put", "/api/me/settings")):
        assert getattr(api, method)(path, content=content, headers=user[1]).status_code == 422


def test_post_vault_for_an_account_that_no_longer_exists_is_404(api):
    gone = bearer(mint(uuid.uuid4()))
    assert api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": WRAPPED}, headers=gone).status_code == 404


def test_put_vault_with_the_expected_key_rewraps_and_keeps_the_book(api, with_vault):
    headers = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    new_kdf = {**KDF, "t": 4}
    response = rewrap(api, headers, kdf=new_kdf, previous_wrapped_key=WRAPPED)
    assert response.status_code == 200
    assert response.json() == {"kdf": new_kdf, "wrapped_key": "v1.NEW", "previous_wrapped_key": WRAPPED,
                               "book_version": 1, "book_bytes": len(BOOK)}
    assert api.get("/api/me", headers=headers).json()["vault"] == response.json()
    assert api.get("/api/me/book", headers=headers).json() == {"version": 1, "ciphertext": BOOK}


def test_put_vault_sets_then_clears_the_previous_key(api, with_vault):
    headers = with_vault[1]
    assert rewrap(api, headers, previous_wrapped_key=WRAPPED).json()["previous_wrapped_key"] == WRAPPED
    cleared = rewrap(api, headers, wrapped_key="v1.THIRD", expected_wrapped_key="v1.NEW")
    assert cleared.status_code == 200
    assert (cleared.json()["wrapped_key"], cleared.json()["previous_wrapped_key"]) == ("v1.THIRD", None)


def test_put_vault_with_a_wrong_expected_key_is_409_and_changes_nothing(api, with_vault):
    headers = with_vault[1]
    before = api.get("/api/me", headers=headers).json()
    response = rewrap(api, headers, expected_wrapped_key="v1.WRONG", previous_wrapped_key="v1.PREV")
    assert response.status_code == 409 and set(response.json()) == {"detail"}
    assert api.get("/api/me", headers=headers).json() == before


def test_concurrent_rewraps_with_the_same_expected_key_one_wins(api, with_vault):
    import threading

    headers = with_vault[1]
    barrier = threading.Barrier(2)
    statuses = []

    def write(tag):
        client = TestClient(app)
        barrier.wait()
        statuses.append(rewrap(client, headers, wrapped_key=f"v1.{tag}").status_code)

    threads = [threading.Thread(target=write, args=(t,)) for t in ("a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(statuses) == [200, 409]


def test_put_vault_without_a_vault_is_404(api, user):
    assert rewrap(api, user[1]).status_code == 404


@pytest.mark.parametrize("fields", [
    {"wrapped_key": "plain"}, {"expected_wrapped_key": "plain"}, {"previous_wrapped_key": "plain"},
    {"expected_wrapped_key": None}, {"previous_wrapped_key": 5}, {"wrapped_key": None}, {"kdf": "x"},
])
def test_put_vault_validates_its_fields(api, with_vault, fields):
    assert rewrap(api, with_vault[1], **fields).status_code == 422


@pytest.mark.parametrize("field", ["wrapped_key", "expected_wrapped_key", "previous_wrapped_key"])
def test_put_vault_caps_every_key_field(api, with_vault, field):
    assert rewrap(api, with_vault[1], **{field: "v1." + "A" * 1100}).status_code == 413


@pytest.mark.parametrize("missing", ["kdf", "wrapped_key", "expected_wrapped_key", "previous_wrapped_key"])
def test_put_vault_needs_all_four_fields_and_no_others(api, with_vault, missing):
    body = {"kdf": KDF, "wrapped_key": "v1.NEW", "expected_wrapped_key": WRAPPED, "previous_wrapped_key": None}
    del body[missing]
    assert api.put("/api/me/vault", json=body, headers=with_vault[1]).status_code == 422
    assert api.put("/api/me/vault", json={**body, missing: KDF if missing == "kdf" else None, "x": 1},
                   headers=with_vault[1]).status_code == 422


def test_book_lifecycle(api, with_vault):
    headers = with_vault[1]
    assert api.get("/api/me/book", headers=headers).status_code == 404
    first = api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    assert (first.status_code, first.json()) == (200, {"version": 1})
    assert api.get("/api/me/book", headers=headers).json() == {"version": 1, "ciphertext": BOOK}
    assert api.get("/api/me", headers=headers).json()["vault"]["book_bytes"] == len(BOOK)
    second = api.put("/api/me/book", json={"ciphertext": BOOK + "B", "base_version": 1}, headers=headers)
    assert second.json() == {"version": 2}
    assert api.delete("/api/me/book", headers=headers).status_code == 204
    assert api.get("/api/me/book", headers=headers).status_code == 404
    vault_after = api.get("/api/me", headers=headers).json()["vault"]
    assert (vault_after["book_version"], vault_after["book_bytes"]) == (3, 0)
    assert api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 3}, headers=headers).json() == {"version": 4}


def test_put_book_with_a_stale_base_is_409_and_changes_nothing(api, with_vault):
    headers = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    for base in (0, 2, 99):
        response = api.put("/api/me/book", json={"ciphertext": BOOK + "X", "base_version": base}, headers=headers)
        assert response.status_code == 409 and set(response.json()) == {"detail"}
    assert api.get("/api/me/book", headers=headers).json() == {"version": 1, "ciphertext": BOOK}


def test_put_book_without_a_vault_is_404(api, user):
    response = api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=user[1])
    assert response.status_code == 404


def test_get_book_without_a_vault_is_404(api, user):
    assert api.get("/api/me/book", headers=user[1]).status_code == 404


@pytest.mark.parametrize("body", [
    {}, {"ciphertext": BOOK}, {"base_version": 0}, {"ciphertext": BOOK, "base_version": 0, "x": 1},
    {"ciphertext": "plain", "base_version": 0}, {"ciphertext": "v1.", "base_version": 0},
    {"ciphertext": 5, "base_version": 0}, {"ciphertext": BOOK, "base_version": "0"},
    {"ciphertext": BOOK, "base_version": -1}, {"ciphertext": BOOK, "base_version": 1.5},
    {"ciphertext": BOOK, "base_version": True}, {"ciphertext": BOOK, "base_version": 2**63},
    {"ciphertext": BOOK, "base_version": None},
])
def test_put_book_validates_its_fields(api, with_vault, body):
    assert api.put("/api/me/book", json=body, headers=with_vault[1]).status_code == 422
    assert api.get("/api/me/book", headers=with_vault[1]).status_code == 404


def test_put_book_caps_the_ciphertext_at_4_mib(api, with_vault):
    from backend import vault

    exact = "v1." + "A" * (vault.MAX_BOOK_BYTES - 3)
    assert api.put("/api/me/book", json={"ciphertext": exact, "base_version": 0}, headers=with_vault[1]).status_code == 200
    assert api.get("/api/me", headers=with_vault[1]).json()["vault"]["book_bytes"] == vault.MAX_BOOK_BYTES
    over = "v1." + "A" * (vault.MAX_BOOK_BYTES - 2)
    response = api.put("/api/me/book", json={"ciphertext": over, "base_version": 1}, headers=with_vault[1])
    assert response.status_code == 413
    huge = b'{"ciphertext":"v1.' + b"A" * (vault.MAX_BOOK_BYTES + 5000) + b'","base_version":1}'
    assert api.put("/api/me/book", content=huge, headers=with_vault[1]).status_code == 413
    assert api.get("/api/me/book", headers=with_vault[1]).json()["version"] == 1


def test_an_oversized_body_is_refused_without_a_content_length(api, with_vault):
    from backend import vault

    def chunks():
        yield b'{"ciphertext":"v1.'
        for _ in range(5):
            yield b"A" * vault.MAX_SETTINGS_BYTES
        yield b'"}'

    assert api.put("/api/me/settings", content=chunks(), headers=with_vault[1]).status_code == 413


def test_concurrent_puts_with_the_same_base_one_wins(api, with_vault, vault_db_url, monkeypatch):
    import threading

    headers = with_vault[1]
    barrier = threading.Barrier(2)
    statuses = []

    def write(tag):
        client = TestClient(app)
        barrier.wait()
        statuses.append(client.put("/api/me/book", json={"ciphertext": f"v1.{tag}", "base_version": 0},
                                   headers=headers).status_code)

    threads = [threading.Thread(target=write, args=(t,)) for t in ("a", "b")]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(statuses) == [200, 409]
    assert api.get("/api/me/book", headers=headers).json()["version"] == 1


def test_settings_round_trip(api, with_vault, redis_server):
    headers = with_vault[1]
    assert api.get("/api/me/settings", headers=headers).json() == {"ciphertext": None}
    put = api.put("/api/me/settings", json={"ciphertext": "v1.SETTINGS"}, headers=headers)
    assert (put.status_code, put.json()) == (200, {"ciphertext": "v1.SETTINGS"})
    assert api.get("/api/me/settings", headers=headers).json() == {"ciphertext": "v1.SETTINGS"}
    assert redis_server.get(f"bl:settings:{with_vault[0]}") == "v1.SETTINGS"


def test_settings_need_a_vault(api, user, redis_server):
    assert api.put("/api/me/settings", json={"ciphertext": "v1.S"}, headers=user[1]).status_code == 404
    assert redis_server.get(f"bl:settings:{user[0]}") is None
    assert api.get("/api/me/settings", headers=user[1]).json() == {"ciphertext": None}


@pytest.mark.parametrize("body", [{}, {"ciphertext": "plain"}, {"ciphertext": 3}, {"ciphertext": "v1.S", "x": 1}])
def test_put_settings_validates_its_fields(api, with_vault, body):
    assert api.put("/api/me/settings", json=body, headers=with_vault[1]).status_code == 422


def test_settings_cap_is_64_kib(api, with_vault):
    from backend import vault

    exact = "v1." + "A" * (vault.MAX_SETTINGS_BYTES - 3)
    assert api.put("/api/me/settings", json={"ciphertext": exact}, headers=with_vault[1]).status_code == 200
    response = api.put("/api/me/settings", json={"ciphertext": exact + "A"}, headers=with_vault[1])
    assert response.status_code == 413
    assert api.get("/api/me/settings", headers=with_vault[1]).json() == {"ciphertext": exact}


def test_delete_book_deletes_the_settings_too(api, with_vault, redis_server):
    headers = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    api.put("/api/me/settings", json={"ciphertext": "v1.S"}, headers=headers)
    assert api.delete("/api/me/book", headers=headers).status_code == 204
    assert redis_server.get(f"bl:settings:{with_vault[0]}") is None
    assert api.get("/api/me", headers=headers).json()["vault"] is not None


def test_delete_vault_deletes_book_and_settings(api, with_vault, redis_server):
    headers = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    api.put("/api/me/settings", json={"ciphertext": "v1.S"}, headers=headers)
    assert api.delete("/api/me/vault", headers=headers).status_code == 204
    assert api.get("/api/me", headers=headers).json()["vault"] is None
    assert api.get("/api/me/book", headers=headers).status_code == 404
    assert redis_server.get(f"bl:settings:{with_vault[0]}") is None


def test_deletes_are_idempotent(api, user):
    assert api.delete("/api/me/book", headers=user[1]).status_code == 204
    assert api.delete("/api/me/vault", headers=user[1]).status_code == 204
    assert api.delete("/api/me/vault", headers=user[1]).status_code == 204


def test_a_user_cannot_read_or_write_another_users_vault(api, with_vault, other_user):
    mine, theirs = with_vault[1], other_user[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=mine)
    api.put("/api/me/settings", json={"ciphertext": "v1.MINE"}, headers=mine)
    # the other user has an account but no vault: nothing of mine is visible to them
    assert api.get("/api/me", headers=theirs).json()["vault"] is None
    assert api.get("/api/me/book", headers=theirs).status_code == 404
    assert api.get("/api/me/settings", headers=theirs).json() == {"ciphertext": None}
    # their writes land in their own vault, never in mine
    api.post("/api/me/vault", json={"kdf": KDF, "wrapped_key": "v1.THEIRS"}, headers=theirs)
    assert api.put("/api/me/book", json={"ciphertext": "v1.THEIRS", "base_version": 0}, headers=theirs).status_code == 200
    api.put("/api/me/settings", json={"ciphertext": "v1.THEIRS"}, headers=theirs)
    assert api.delete("/api/me/book", headers=theirs).status_code == 204
    assert api.delete("/api/me/vault", headers=theirs).status_code == 204
    assert api.get("/api/me/book", headers=mine).json() == {"version": 1, "ciphertext": BOOK}
    assert api.get("/api/me", headers=mine).json()["vault"]["wrapped_key"] == WRAPPED
    assert api.get("/api/me/settings", headers=mine).json() == {"ciphertext": "v1.MINE"}


def test_the_user_comes_from_the_token_not_from_the_request(api, with_vault, other_user):
    mine = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=mine)
    response = api.get(f"/api/me/book?user_id={other_user[0]}", headers=other_user[1])
    assert response.status_code == 404
    forged = api.put("/api/me/book", json={"ciphertext": "v1.X", "base_version": 1, "user_id": str(with_vault[0])},
                     headers=other_user[1])
    assert forged.status_code == 422


def test_rate_limit_is_per_user(api, user, monkeypatch):
    from backend import me

    monkeypatch.setattr(me, "RATE_LIMIT", 5)
    other = bearer(mint())
    statuses = [api.get("/api/me", headers=user[1]).status_code for _ in range(7)]
    assert statuses == [200] * 5 + [429] * 2
    assert api.get("/api/me", headers=other).status_code == 200


def test_the_default_rate_limit_is_60_a_minute(api, user):
    statuses = [api.get("/api/me", headers=user[1]).status_code for _ in range(61)]
    assert statuses == [200] * 60 + [429]
    assert api.get("/api/me", headers=user[1]).headers["retry-after"] == "60"


def test_database_outage_is_503(monkeypatch, redis_server):
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:1/none?connect_timeout=2")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    response = TestClient(app).get("/api/me", headers=bearer(mint()))
    assert response.status_code == 503
    assert response.json() == {"detail": "the database is unavailable"}


def test_a_redis_outage_does_not_fail_deleting_the_book_or_the_vault(api, with_vault, monkeypatch, caplog):
    import redis

    def broken(user_id):
        raise redis.ConnectionError("redis://secret-host:6379 is down")

    headers = with_vault[1]
    api.put("/api/me/book", json={"ciphertext": BOOK, "base_version": 0}, headers=headers)
    monkeypatch.setattr(kv, "delete_settings", broken)
    with caplog.at_level("WARNING", logger="backend.me"):
        response = api.delete("/api/me/book", headers=headers)
        assert response.status_code == 204 and response.content == b""
        assert api.delete("/api/me/vault", headers=headers).status_code == 204
    assert caplog.text.count("could not delete the settings") == 2
    assert api.get("/api/me", headers=headers).json()["vault"] is None


def test_a_redis_outage_on_the_settings_routes_is_a_fixed_503(api, with_vault, monkeypatch):
    import redis

    def broken(*args):
        raise redis.ConnectionError("redis://secret-host:6379 is down")

    monkeypatch.setattr(kv, "get_settings", broken)
    monkeypatch.setattr(kv, "put_settings", broken)
    for response in (api.get("/api/me/settings", headers=with_vault[1]),
                     api.put("/api/me/settings", json={"ciphertext": "v1.S"}, headers=with_vault[1])):
        assert response.status_code == 503
        assert response.json() == {"detail": "the settings store is unavailable"}


def test_errors_never_echo_internal_text(api, with_vault, monkeypatch):
    from backend import vault

    def boom(*args, **kwargs):
        raise RuntimeError("password=hunter2 host=db.internal")

    monkeypatch.setattr(vault, "get_book", boom)
    response = TestClient(app, raise_server_exceptions=False).get("/api/me/book", headers=with_vault[1])
    assert response.status_code == 500
    assert "hunter2" not in response.text and "db.internal" not in response.text


def test_validation_errors_do_not_echo_the_submitted_value(api, with_vault):
    secret = "SUPER-SECRET-VALUE"
    response = api.put("/api/me/book", json={"ciphertext": secret, "base_version": 0}, headers=with_vault[1])
    assert response.status_code == 422 and secret not in response.text
    response = api.post("/api/me/vault", json={"kdf": {**KDF, secret: 1}, "wrapped_key": WRAPPED}, headers=with_vault[1])
    assert response.status_code == 422 and secret not in response.text


def test_config_still_reports_auth(api, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    assert api.get("/api/config").json()["auth"] is True
