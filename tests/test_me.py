"""The signed-in API: token verification, the key-value layer and the account routes.

Authentication tests need no services. Database tests run against a real Postgres named by
TEST_DATABASE_URL (each module run creates and drops its own database); Redis is
`fakeredis`, and `TEST_REDIS_URL` additionally enables one test against a real server.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from datetime import date as date_, datetime, timezone
from pathlib import Path

import fakeredis
import httpx
import jwt
import pytest
import redis
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

psycopg = pytest.importorskip("psycopg")

from backend import auth, db, kv, me  # noqa: E402
from backend.agent.categories import CONSENT_VERSION  # noqa: E402
from backend.main import app  # noqa: E402
from backend.store import Store  # noqa: E402
from scripts import config, vault  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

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
    """No service is configured unless a test asks for it; the view cache is fresh."""
    for name in ("DATABASE_URL", "POSTGRES_URL", "REDIS_URL", "KV_URL", "SUPABASE_URL",
                 "NEXT_PUBLIC_SUPABASE_URL", "SUPABASE_JWT_SECRET", "SUPABASE_SERVICE_ROLE_KEY",
                 "DATABASE_ADMIN_URL", "DATA_MASTER_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(kv, "_client", None)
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


def test_without_redis_cache_and_limit_are_noops(caplog):
    user = uuid.uuid4()
    kv.put_cached_views(user, 1, "h", {"a": 1})
    assert kv.get_cached_views(user, 1, "h") is None
    assert all(kv.hit_rate_limit("u", limit=1) is False for _ in range(5))
    assert sum("REDIS_URL" in r.message for r in caplog.records) <= 1


def test_sandbox_creations_count_per_address_and_day(redis_server):
    assert [kv.sandbox_creations("203.0.113.7") for _ in range(3)] == [1, 2, 3]
    assert kv.sandbox_creations("203.0.113.8") == 1
    key = f"bl:sandbox:203.0.113.7:{datetime.now(timezone.utc).date().isoformat()}"
    assert redis_server.get(key) == "3" and 0 < redis_server.ttl(key) <= 2 * 86400


def test_sandbox_creations_fail_closed(monkeypatch):
    with pytest.raises(kv.Unavailable):
        kv.sandbox_creations("203.0.113.7")

    class Down:
        def pipeline(self):
            raise redis.ConnectionError("redis://secret-host:6379 is down")

    monkeypatch.setattr(kv, "_client", Down())
    with pytest.raises(kv.Unavailable):
        kv.sandbox_creations("203.0.113.7")


def test_delete_user_keys_removes_only_that_users_keys(redis_server):
    mine, theirs = uuid.uuid4(), uuid.uuid4()
    for owner in (mine, theirs):
        redis_server.set(f"bl:rate:{owner}:5", "1")
        redis_server.set(f"bl:views:{owner}:1:h", "{}")
    redis_server.set("bl:views:demo:1:h", "{}")
    kv.delete_user_keys(mine)
    assert sorted(redis_server.keys("*")) == sorted(
        [f"bl:rate:{theirs}:5", f"bl:views:{theirs}:1:h", "bl:views:demo:1:h"])


@pytest.mark.skipif(not os.environ.get("TEST_REDIS_URL"), reason="TEST_REDIS_URL is not set")
def test_against_a_real_redis(monkeypatch):
    monkeypatch.setenv("REDIS_URL", os.environ["TEST_REDIS_URL"])
    user = uuid.uuid4()
    try:
        kv.put_cached_views(user, 1, "h", {"a": 1})
        assert kv.get_cached_views(user, 1, "h") == {"a": 1}
        assert kv.sandbox_creations(f"test-{user}") == 1
        kv.delete_user_keys(user)
        assert kv.get_cached_views(user, 1, "h") is None
    finally:
        kv.client().delete(f"bl:sandbox:test-{user}:{datetime.now(timezone.utc).date().isoformat()}")


# --- the router without a database --------------------------------------------------------


@pytest.fixture
def client():
    return TestClient(app)


ME_ROUTES = [
    ("get", "/api/me"), ("delete", "/api/me"),
    ("post", "/api/me/book"), ("delete", "/api/me/book"),
    ("get", "/api/me/views"), ("get", "/api/me/transactions"),
    ("post", "/api/me/drafts/check"), ("post", "/api/me/drafts"),
    ("get", "/api/me/settings"), ("put", "/api/me/settings"),
    ("put", "/api/me/preferences"), ("get", "/api/me/activity"), ("get", "/api/me/export"),
]


def test_me_routes_require_a_token(client):
    for method, path in ME_ROUTES:
        assert getattr(client, method)(path).status_code == 401, (method, path)
    assert client.get("/api/me", headers=bearer("garbage")).status_code == 401


@pytest.mark.parametrize("anonymous", [False, True])
def test_me_routes_answer_503_without_a_database(client, monkeypatch, anonymous):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    headers = bearer(mint(anonymous=anonymous))
    for method, path in ME_ROUTES:
        response = getattr(client, method)(path, headers=headers)
        assert response.status_code == 503, (method, path)
        assert response.json() == {"detail": "accounts are not configured on this server"}


def test_the_database_url_of_the_owner_is_no_substitute_for_the_api_role(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("POSTGRES_URL", "postgresql://owner@127.0.0.1:1/none")
    assert client.get("/api/me", headers=bearer(mint())).status_code == 503


def test_only_the_listed_routes_exist(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    headers = bearer(mint())
    for method, path in [("post", "/api/me/vault"), ("put", "/api/me/vault"), ("delete", "/api/me/vault"),
                         ("put", "/api/me/book")]:
        assert getattr(client, method)(path, headers=headers).status_code in (404, 405), (method, path)


def test_demo_routes_keep_working_without_an_account(client):
    assert client.get("/api/goals").status_code == 200
    assert client.get("/api/config").status_code == 200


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


# --- the account routes --------------------------------------------------------------------

BLOCKS = re.findall(r"```beancount\n(.*?)```", (ROOT / "agent" / "system.md").read_text(encoding="utf-8"), re.S)
BUY = BLOCKS[0]
PRICE = "2026-12-01 price EUR 1.1 USD\n"
BAD = '2026-12-01 * "x"\n  Assets:Nowhere  1 USD\n  Equity:Funding:Nowhere\n'
USER_TABLES = ("books", "settings", "preferences", "conversations", "proposals", "activity")


@pytest.fixture
def api(bl_api_url, vault_db_url, monkeypatch, redis_server):
    monkeypatch.setenv("DATABASE_URL", bl_api_url)
    monkeypatch.setenv("DATABASE_ADMIN_URL", vault_db_url)
    monkeypatch.setenv("DATA_MASTER_KEY", "k1:" + base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    return TestClient(app)


def raw(db_url, sql, *params):
    with psycopg.connect(db_url, autocommit=True) as conn:
        return conn.execute(sql, params).fetchall()


def new_user(db_url, *, anonymous=False):
    """A fresh user: (id, headers). The row in auth.users exists, as Supabase creates it."""
    user_id = uuid.uuid4()
    email = None if anonymous else f"{user_id}@example.test"
    raw(db_url, "insert into auth.users (id, email) values (%s, %s) returning id", user_id, email)
    return user_id, bearer(mint(user_id, email=email, anonymous=anonymous or None))


@pytest.fixture
def user(vault_db_url):
    return new_user(vault_db_url)


@pytest.fixture
def other_user(vault_db_url):
    return new_user(vault_db_url)


@pytest.fixture
def booked(api, user):
    """A user with a demo book."""
    assert api.post("/api/me/book", json={"kind": "demo"}, headers=user[1]).status_code == 201
    return user


def row_counts(db_url, user_id) -> dict:
    return {table: raw(db_url, f"select count(*) from {table} where user_id = %s", user_id)[0][0]
            for table in USER_TABLES}


def activity_kinds(api, headers) -> list[str]:
    return [item["kind"] for item in api.get("/api/me/activity", headers=headers).json()["items"]]


def book_version(api, headers) -> int:
    return api.get("/api/me", headers=headers).json()["book"]["version"]


def own_settings(api, headers) -> dict:
    return api.get("/api/me/settings", headers=headers).json()["settings"]


# --- account and book ---


def test_me_of_an_account_without_a_book(api, user):
    body = api.get("/api/me", headers=user[1]).json()
    assert body["user"] == {"id": str(user[0]), "email": f"{user[0]}@example.test", "sandbox": False}
    assert body["book"] is None
    assert body["preferences"]["assistant_enabled"] is False
    assert body["preferences"]["retention"] == "none"
    assert body["preferences"]["consent_version"] is None
    assert body["preferences"]["sandbox"] is False
    assert body["preferences"]["last_used_at"]


def test_an_account_is_given_no_book_by_reading_it(api, user, vault_db_url):
    api.get("/api/me", headers=user[1])
    assert row_counts(vault_db_url, user[0])["books"] == 0


def test_post_book_creates_it_and_me_reports_it(api, user):
    response = api.post("/api/me/book", json={"kind": "demo"}, headers=user[1])
    assert response.status_code == 201
    created = response.json()
    assert created["kind"] == "demo" and created["version"] > 0
    assert api.get("/api/me", headers=user[1]).json()["book"] == created


def test_an_empty_book_can_be_created(api, user):
    assert api.post("/api/me/book", json={"kind": "empty"}, headers=user[1]).json()["kind"] == "empty"
    assert api.get("/api/me/transactions", headers=user[1]).json() == {"items": [], "next": None}


def test_post_book_twice_is_409_and_keeps_the_first(api, booked):
    before = api.get("/api/me", headers=booked[1]).json()["book"]
    response = api.post("/api/me/book", json={"kind": "empty"}, headers=booked[1])
    assert response.status_code == 409
    assert api.get("/api/me", headers=booked[1]).json()["book"] == before


@pytest.mark.parametrize("body", [{}, {"kind": "other"}, {"kind": 3}, {"kind": "demo", "x": 1}, {"kind": None}])
def test_post_book_validates_its_body(api, user, body):
    assert api.post("/api/me/book", json=body, headers=user[1]).status_code == 422


def test_delete_book_removes_what_was_encrypted_under_it(api, booked, vault_db_url):
    headers = booked[1]
    assert api.put("/api/me/settings", json=own_settings(api, headers), headers=headers).status_code == 200
    assert api.delete("/api/me/book", headers=headers).status_code == 204
    counts = row_counts(vault_db_url, booked[0])
    assert counts["books"] == counts["settings"] == counts["conversations"] == counts["proposals"] == 0
    assert api.get("/api/me", headers=headers).json()["book"] is None
    assert api.delete("/api/me/book", headers=headers).status_code == 204
    assert api.post("/api/me/book", json={"kind": "empty"}, headers=headers).status_code == 201


# --- sandboxes ---


def test_anonymous_user_gets_a_demo_sandbox(api, vault_db_url, redis_server):
    user_id, headers = new_user(vault_db_url, anonymous=True)
    body = api.get("/api/me", headers=headers).json()
    assert body["user"]["sandbox"] is True and body["user"]["email"] is None
    assert body["book"]["kind"] == "demo" and body["book"]["version"] > 0
    assert body["preferences"]["sandbox"] is True
    assert api.get("/api/me", headers=headers).json()["book"] == body["book"]
    assert [redis_server.get(k) for k in redis_server.keys("bl:sandbox:*")] == ["1"]
    assert api.get("/api/me/views", headers=headers).status_code == 200


def test_an_anonymous_user_is_marked_a_sandbox_by_any_route(api, vault_db_url):
    user_id, headers = new_user(vault_db_url, anonymous=True)
    assert api.get("/api/me/activity", headers=headers).status_code == 200
    assert raw(vault_db_url, "select sandbox from preferences where user_id = %s", user_id) == [(True,)]


def test_sixth_sandbox_from_one_address_is_429(api, vault_db_url):
    address = {"X-Forwarded-For": "198.51.100.9"}
    for _ in range(5):
        _, headers = new_user(vault_db_url, anonymous=True)
        assert api.get("/api/me", headers={**headers, **address}).status_code == 200
    sixth_id, sixth = new_user(vault_db_url, anonymous=True)
    response = api.get("/api/me", headers={**sixth, **address})
    assert response.status_code == 429 and int(response.headers["retry-after"]) > 0
    assert row_counts(vault_db_url, sixth_id)["books"] == 0
    _, elsewhere = new_user(vault_db_url, anonymous=True)
    assert api.get("/api/me", headers={**elsewhere, "X-Forwarded-For": "198.51.100.10"}).status_code == 200


def test_a_sandbox_that_already_has_a_book_is_not_counted_again(api, vault_db_url, redis_server):
    _, headers = new_user(vault_db_url, anonymous=True)
    for _ in range(8):
        assert api.get("/api/me", headers=headers).status_code == 200
    assert [redis_server.get(k) for k in redis_server.keys("bl:sandbox:*")] == ["1"]


def test_an_anonymous_user_creating_a_book_counts_as_a_sandbox_creation(api, vault_db_url):
    address = {"X-Forwarded-For": "198.51.100.20"}
    for _ in range(5):
        _, headers = new_user(vault_db_url, anonymous=True)
        assert api.post("/api/me/book", json={"kind": "empty"}, headers={**headers, **address}).status_code == 201
    _, sixth = new_user(vault_db_url, anonymous=True)
    assert api.post("/api/me/book", json={"kind": "empty"}, headers={**sixth, **address}).status_code == 429


def test_real_accounts_are_not_limited_by_the_sandbox_count(api, vault_db_url):
    address = {"X-Forwarded-For": "198.51.100.30"}
    for _ in range(7):
        _, headers = new_user(vault_db_url)
        assert api.post("/api/me/book", json={"kind": "demo"}, headers={**headers, **address}).status_code == 201


def test_sandbox_creation_without_redis_is_503_and_creates_nothing(api, vault_db_url, monkeypatch):
    monkeypatch.setattr(kv, "_client", None)
    user_id, headers = new_user(vault_db_url, anonymous=True)
    response = api.get("/api/me", headers=headers)
    assert response.status_code == 503
    assert response.json() == {"detail": "sandboxes cannot be created right now"}
    assert row_counts(vault_db_url, user_id)["books"] == 0


def test_sandbox_creation_with_redis_down_is_503_and_creates_nothing(api, vault_db_url, monkeypatch):
    class Down:
        def pipeline(self):
            raise redis.ConnectionError("redis://secret-host:6379 is down")

    monkeypatch.setattr(kv, "_client", Down())
    user_id, headers = new_user(vault_db_url, anonymous=True)
    response = api.get("/api/me", headers=headers)
    assert response.status_code == 503 and "secret-host" not in response.text
    assert row_counts(vault_db_url, user_id)["books"] == 0


# --- views and transactions ---


def test_views_are_computed_from_the_stored_book(api, booked):
    views = api.get("/api/me/views", headers=booked[1]).json()
    assert views == json.loads(json.dumps(vault.views(vault.seed("demo"))))
    assert views["goals"]


def test_views_use_the_stored_settings(api, booked, monkeypatch):
    seen = []
    real = vault.views
    monkeypatch.setattr(vault, "views", lambda journal, document=None: seen.append(document) or real(journal, document))
    headers = booked[1]
    api.get("/api/me/views", headers=headers)
    document = own_settings(api, headers)
    assert api.put("/api/me/settings", json=document, headers=headers).status_code == 200
    api.get("/api/me/views", headers=headers)
    assert seen[0] is None and seen[1] == document


@pytest.mark.parametrize("path", ["/api/me/views", "/api/me/transactions", "/api/me/settings"])
def test_routes_that_read_the_book_are_404_without_one(api, user, path):
    response = api.get(path, headers=user[1])
    assert response.status_code == 404
    assert response.json() == {"detail": "this account has no book: create one with POST /api/me/book"}


def test_transactions_page_newest_first(api, booked):
    headers = booked[1]
    first = api.get("/api/me/transactions", params={"limit": 5}, headers=headers).json()
    expected = vault.transactions(vault.seed("demo"), limit=5)
    assert first == json.loads(json.dumps(expected))
    assert len(first["items"]) == 5 and first["next"] == first["items"][-1]["id"]
    second = api.get("/api/me/transactions", params={"limit": 5, "before": first["next"]}, headers=headers).json()
    assert second["items"][0]["id"] < first["items"][-1]["id"]


def test_transactions_filter_by_account(api, booked):
    headers = booked[1]
    items = api.get("/api/me/transactions", params={"account": "Assets:Broker:Alpha"}, headers=headers).json()["items"]
    assert items and all(any(p["account"].startswith("Assets:Broker:Alpha") for p in t["postings"]) for t in items)


@pytest.mark.parametrize("query", ["limit=0", "limit=201", "limit=abc", "before=0", "before=x", "other=1",
                                   "account=" + "A" * 201])
def test_transactions_validate_the_query_without_echoing_it(api, booked, query):
    response = api.get(f"/api/me/transactions?{query}", headers=booked[1])
    assert response.status_code == 422
    assert "abc" not in response.text and "AAAA" not in response.text


# --- drafts ---


def test_check_describes_a_valid_draft_and_writes_nothing(api, booked):
    headers = booked[1]
    version = book_version(api, headers)
    body = api.post("/api/me/drafts/check", json={"draft": BUY}, headers=headers).json()
    assert body["errors"] == []
    assert body["entry"] == vault.preview(vault.seed("demo"), BUY)["entry"]
    assert body["summary"] == vault.describe(body["entry"])
    assert body["summary"]["kind"] == "buy"
    assert book_version(api, headers) == version
    assert "entry_recorded" not in activity_kinds(api, headers)


def test_check_reports_the_errors_of_a_bad_draft(api, booked):
    body = api.post("/api/me/drafts/check", json={"draft": BAD}, headers=booked[1]).json()
    assert body["errors"] and body["entry"] == "" and body["summary"] is None


def test_check_of_text_with_nothing_to_confirm_is_an_error(api, booked):
    body = api.post("/api/me/drafts/check", json={"draft": "; just a comment\n"}, headers=booked[1]).json()
    assert body["errors"] and body["summary"] is None


@pytest.mark.parametrize("body", [{}, {"draft": 3}, {"draft": None}, {"draft": "x", "base_version": 1}])
def test_check_validates_its_body(api, booked, body):
    assert api.post("/api/me/drafts/check", json=body, headers=booked[1]).status_code == 422


def test_check_without_a_book_is_404(api, user):
    assert api.post("/api/me/drafts/check", json={"draft": PRICE}, headers=user[1]).status_code == 404


def test_post_draft_records_it_and_moves_the_version(api, booked):
    headers = booked[1]
    version = book_version(api, headers)
    response = api.post("/api/me/drafts", json={"draft": BUY, "base_version": version}, headers=headers)
    assert response.status_code == 201 and response.json() == {"version": version + 1}
    assert book_version(api, headers) == version + 1
    assert api.get("/api/me/export", headers=headers).json()["journal"] == vault.append(vault.seed("demo"), BUY)
    assert "entry_recorded" in activity_kinds(api, headers)


def test_post_draft_with_errors_is_422_and_changes_nothing(api, booked):
    headers = booked[1]
    version = book_version(api, headers)
    response = api.post("/api/me/drafts", json={"draft": BAD, "base_version": version}, headers=headers)
    assert response.status_code == 422 and response.json()["detail"]
    assert book_version(api, headers) == version
    assert "entry_recorded" not in activity_kinds(api, headers)


def test_post_draft_with_a_stale_base_is_409_and_changes_nothing(api, booked):
    headers = booked[1]
    version = book_version(api, headers)
    assert api.post("/api/me/drafts", json={"draft": PRICE, "base_version": version}, headers=headers).status_code == 201
    response = api.post("/api/me/drafts", json={"draft": BUY, "base_version": version}, headers=headers)
    assert response.status_code == 409
    assert book_version(api, headers) == version + 1
    assert activity_kinds(api, headers).count("entry_recorded") == 1


@pytest.mark.parametrize("body", [{"draft": PRICE}, {"base_version": 1}, {"draft": PRICE, "base_version": "1"},
                                  {"draft": PRICE, "base_version": True}, {"draft": PRICE, "base_version": 1.5},
                                  {"draft": 3, "base_version": 1}])
def test_post_draft_validates_its_body(api, booked, body):
    assert api.post("/api/me/drafts", json=body, headers=booked[1]).status_code == 422


def test_post_draft_without_a_book_is_404(api, user):
    assert api.post("/api/me/drafts", json={"draft": PRICE, "base_version": 1}, headers=user[1]).status_code == 404


def test_concurrent_drafts_on_one_version_one_wins(api, booked):
    import threading

    headers = booked[1]
    version = book_version(api, headers)
    statuses = []
    gate = threading.Barrier(2)

    def write(day):
        gate.wait(5)
        draft = f"2026-12-{day:02d} price EUR 1.1{day} USD\n"
        statuses.append(TestClient(app).post(
            "/api/me/drafts", json={"draft": draft, "base_version": version}, headers=headers).status_code)

    threads = [threading.Thread(target=write, args=(day,)) for day in (3, 4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(statuses) == [201, 409]
    assert book_version(api, headers) == version + 1


def test_an_oversized_body_is_refused_without_a_content_length(api, booked):
    def chunks():
        for _ in range(200):
            yield b"x" * 1024

    response = api.post("/api/me/drafts/check", content=chunks(), headers=booked[1])
    assert response.status_code == 413


@pytest.mark.parametrize("content", [b"", b"not json", b"[1]", b"5", b'"x"', b"null"])
def test_bodies_must_be_json_objects(api, booked, content):
    assert api.post("/api/me/drafts/check", content=content, headers=booked[1]).status_code == 422


# --- settings and preferences ---


def test_settings_round_trip_and_are_logged(api, booked):
    headers = booked[1]
    body = api.get("/api/me/settings", headers=headers).json()
    assert set(body) == {"settings", "choices"}
    saved = api.put("/api/me/settings", json=body["settings"], headers=headers)
    assert saved.status_code == 200 and saved.json()["settings"] == body["settings"]
    assert api.get("/api/me/export", headers=headers).json()["settings"] == body["settings"]
    assert "settings_changed" in activity_kinds(api, headers)


def test_settings_that_the_engine_rejects_are_422_and_not_stored(api, booked):
    headers = booked[1]
    response = api.put("/api/me/settings", json={"goals": "nonsense"}, headers=headers)
    assert response.status_code == 422 and response.json()["detail"]
    assert api.get("/api/me/export", headers=headers).json()["settings"] is None
    assert "settings_changed" not in activity_kinds(api, headers)


def test_settings_cap_the_body(api, booked):
    response = api.put("/api/me/settings", json={"x": "y" * 70_000}, headers=booked[1])
    assert response.status_code == 413


def test_put_settings_without_a_book_is_404(api, user):
    assert api.put("/api/me/settings", json={}, headers=user[1]).status_code == 404


def test_assistant_requires_the_current_consent_to_turn_on(api, user):
    headers = user[1]
    response = api.put("/api/me/preferences", json={"assistant_enabled": True, "consent_version": CONSENT_VERSION},
                       headers=headers)
    assert response.status_code == 200
    body = response.json()
    assert body["assistant_enabled"] is True and body["consent_version"] == CONSENT_VERSION and body["consented_at"]
    stored = api.get("/api/me", headers=headers).json()["preferences"]
    assert {**stored, "last_used_at": None} == {**body, "last_used_at": None}
    assert activity_kinds(api, headers)[0] == "assistant_on"


def test_accepting_new_terms_while_the_assistant_is_on_is_logged(api, user, monkeypatch, vault_db_url):
    headers = user[1]
    turn_on = {"assistant_enabled": True, "consent_version": CONSENT_VERSION}
    assert api.put("/api/me/preferences", json=turn_on, headers=headers).status_code == 200
    # The same text again is not a change.
    assert api.put("/api/me/preferences", json=turn_on, headers=headers).status_code == 200
    assert activity_kinds(api, headers).count("assistant_consent") == 0
    raw(vault_db_url, "update preferences set consent_version = %s where user_id = %s returning 1",
        CONSENT_VERSION - 1, user[0])
    assert api.put("/api/me/preferences", json=turn_on, headers=headers).status_code == 200
    items = api.get("/api/me/activity", headers=headers).json()["items"]
    consent = [i for i in items if i["kind"] == "assistant_consent"]
    assert [i["description"] for i in consent] == ["Accepted the updated assistant terms"]
    assert [i["kind"] for i in items].count("assistant_on") == 1


def test_assistant_cannot_be_enabled_with_an_old_consent_version(api, user, monkeypatch):
    headers = user[1]
    monkeypatch.setattr(me, "CONSENT_VERSION", CONSENT_VERSION + 1)
    response = api.put("/api/me/preferences", json={"assistant_enabled": True, "consent_version": CONSENT_VERSION},
                       headers=headers)
    assert response.status_code == 409
    assert api.get("/api/me", headers=headers).json()["preferences"]["assistant_enabled"] is False
    assert "assistant_on" not in activity_kinds(api, headers)


@pytest.mark.parametrize("body", [
    {"assistant_enabled": True},
    {"assistant_enabled": True, "consent_version": "1"},
    {"assistant_enabled": True, "consent_version": True},
    {"assistant_enabled": False, "consent_version": CONSENT_VERSION},
    {"consent_version": CONSENT_VERSION},
    {"assistant_enabled": "yes"},
    {"retention": "7d"},
    {"retention": None},
    {"unknown": 1},
    {},
])
def test_preferences_validate_their_body(api, user, body):
    assert api.put("/api/me/preferences", json=body, headers=user[1]).status_code == 422
    assert api.get("/api/me", headers=user[1]).json()["preferences"]["assistant_enabled"] is False


def test_turning_the_assistant_off_and_changing_retention(api, user):
    headers = user[1]
    api.put("/api/me/preferences", json={"assistant_enabled": True, "consent_version": CONSENT_VERSION}, headers=headers)
    off = api.put("/api/me/preferences", json={"assistant_enabled": False}, headers=headers).json()
    assert off["assistant_enabled"] is False
    for retention in ("30d", "forever", "none"):
        assert api.put("/api/me/preferences", json={"retention": retention}, headers=headers).json()["retention"] == retention
    kinds = activity_kinds(api, headers)
    assert kinds.count("assistant_on") == 1 and kinds.count("assistant_off") == 1
    assert kinds.count("retention_changed") == 3


def test_unchanged_preferences_are_not_logged(api, user):
    headers = user[1]
    api.put("/api/me/preferences", json={"retention": "none"}, headers=headers)
    api.put("/api/me/preferences", json={"assistant_enabled": False}, headers=headers)
    assert activity_kinds(api, headers) == []


# --- activity and export ---


def test_activity_pages_newest_first_fifty_at_a_time(api, user):
    with db.user_tx(user[0]) as conn:
        store = Store(conn, user[0])
        for n in range(120):
            store.log("entry_recorded", f"Recorded an entry {n}")
    headers = user[1]
    first = api.get("/api/me/activity", headers=headers).json()
    assert len(first["items"]) == 50 and first["next"] == first["items"][-1]["id"]
    assert first["items"][0]["description"] == "Recorded an entry 119"
    second = api.get("/api/me/activity", params={"before": first["next"]}, headers=headers).json()
    assert len(second["items"]) == 50 and second["items"][0]["description"] == "Recorded an entry 69"
    third = api.get("/api/me/activity", params={"before": second["next"]}, headers=headers).json()
    assert len(third["items"]) == 20 and third["next"] is None
    assert {"id", "at", "kind", "description"} == set(third["items"][0])


@pytest.mark.parametrize("query", ["before=0", "before=x", "limit=5", "before=99999999999999999999",
                                   f"before={2**63}"])
def test_activity_validates_its_query(api, user, query):
    assert api.get(f"/api/me/activity?{query}", headers=user[1]).status_code == 422


def test_activity_descriptions_name_categories_not_values(api, booked):
    headers = booked[1]
    api.post("/api/me/drafts", json={"draft": BUY, "base_version": book_version(api, headers)}, headers=headers)
    api.put("/api/me/settings", json=own_settings(api, headers), headers=headers)
    api.get("/api/me/export", headers=headers)
    descriptions = [i["description"] for i in api.get("/api/me/activity", headers=headers).json()["items"]]
    assert descriptions == ["Exported data", "Changed settings", "Recorded an entry", "Created a book"]


def test_export_is_a_json_attachment_of_everything_stored(api, booked):
    headers = booked[1]
    api.put("/api/me/preferences", json={"retention": "30d"}, headers=headers)
    response = api.get("/api/me/export", headers=headers)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == 'attachment; filename="blue-ledger-export.json"'
    body = response.json()
    assert body["journal"] == vault.seed("demo")
    assert body["preferences"]["retention"] == "30d"
    assert set(body) == {"journal", "settings", "preferences", "conversations", "activity"}
    assert activity_kinds(api, headers)[0] == "export"


# --- use marks ---


MARKING_REQUESTS = [
    ("get", "/api/me", None), ("post", "/api/me/book", {"kind": "empty"}), ("delete", "/api/me/book", None),
    ("get", "/api/me/views", None), ("get", "/api/me/transactions", None),
    ("post", "/api/me/drafts/check", {"draft": PRICE}), ("get", "/api/me/settings", None),
    ("put", "/api/me/preferences", {"retention": "30d"}), ("get", "/api/me/activity", None),
    ("get", "/api/me/export", None),
]


@pytest.mark.parametrize("method, path, body", MARKING_REQUESTS, ids=[f"{m} {p}" for m, p, _ in MARKING_REQUESTS])
def test_successful_requests_mark_the_account_as_used(api, vault_db_url, method, path, body):
    user_id, headers = new_user(vault_db_url)
    if path != "/api/me/book":
        api.post("/api/me/book", json={"kind": "demo"}, headers=headers)
    raw(vault_db_url, "update preferences set last_used_at = null where user_id = %s returning 1", user_id)
    assert api.request(method, path, headers=headers, json=body).status_code in (200, 204, 201), path
    assert raw(vault_db_url, "select last_used_at from preferences where user_id = %s", user_id)[0][0] is not None


def test_a_draft_and_a_settings_change_mark_the_account_as_used(api, booked, vault_db_url):
    headers = booked[1]
    for method, path, body in [
        ("post", "/api/me/drafts", {"draft": PRICE, "base_version": book_version(api, headers)}),
        ("put", "/api/me/settings", own_settings(api, headers)),
    ]:
        raw(vault_db_url, "update preferences set last_used_at = null where user_id = %s returning 1", booked[0])
        assert api.request(method, path, headers=headers, json=body).status_code in (200, 201), path
        assert raw(vault_db_url, "select last_used_at from preferences where user_id = %s", booked[0])[0][0] is not None


# --- isolation ---


def test_a_user_reaches_only_their_own_book(api, booked, other_user):
    mine, theirs = booked[1], other_user[1]
    assert api.get("/api/me", headers=theirs).json()["book"] is None
    assert api.get("/api/me/views", headers=theirs).status_code == 404
    version = book_version(api, mine)
    assert api.post("/api/me/drafts", json={"draft": PRICE, "base_version": version}, headers=theirs).status_code == 404
    assert api.delete("/api/me/book", headers=theirs).status_code == 204
    assert book_version(api, mine) == version
    assert api.get("/api/me/activity", headers=theirs).json()["items"] == []


def test_the_user_comes_from_the_token_not_from_the_request(api, booked, other_user):
    response = api.get(f"/api/me?user_id={booked[0]}", headers=other_user[1])
    assert response.json()["book"] is None and response.json()["user"]["id"] == str(other_user[0])


# --- second factor ---

MFA_REQUIRED = "Enter the code from your authenticator app."


def enroll_factor(db_url, user_id, status="verified", factor_type="totp"):
    raw(db_url, "insert into auth.mfa_factors (user_id, status, factor_type) values (%s, %s, %s) returning id",
        user_id, status, factor_type)


def headers_with_aal(user_id, aal):
    return bearer(mint(user_id, email=f"{user_id}@example.test", extra={"aal": aal} if aal else None))


def test_a_password_only_token_of_a_user_with_a_verified_factor_is_refused(api, booked, vault_db_url):
    enroll_factor(vault_db_url, booked[0])
    for headers in (booked[1], headers_with_aal(booked[0], "aal1")):
        response = api.get("/api/me", headers=headers)
        assert response.status_code == 401
        assert response.json() == {"detail": MFA_REQUIRED}
        assert response.headers["www-authenticate"] == "Bearer"


def test_every_account_route_refuses_a_password_only_token_when_a_factor_is_enrolled(api, booked, vault_db_url):
    enroll_factor(vault_db_url, booked[0])
    version = book_version(api, headers_with_aal(booked[0], "aal2"))
    for method, path in ME_ROUTES + [("post", "/api/me/assistant/messages")]:
        response = getattr(api, method)(path, headers=booked[1])
        assert response.status_code == 401 and response.json() == {"detail": MFA_REQUIRED}, (method, path)
    assert book_version(api, headers_with_aal(booked[0], "aal2")) == version


def test_a_token_that_passed_the_second_factor_is_accepted(api, booked, vault_db_url):
    enroll_factor(vault_db_url, booked[0])
    headers = headers_with_aal(booked[0], "aal2")
    assert api.get("/api/me", headers=headers).status_code == 200
    assert api.get("/api/me/views", headers=headers).status_code == 200


def test_a_user_without_a_verified_factor_needs_no_code(api, booked, vault_db_url):
    assert api.get("/api/me", headers=booked[1]).status_code == 200
    enroll_factor(vault_db_url, booked[0], status="unverified")
    assert api.get("/api/me", headers=booked[1]).status_code == 200


def test_a_factor_of_another_user_does_not_count(api, booked, other_user, vault_db_url):
    enroll_factor(vault_db_url, other_user[0])
    assert api.get("/api/me", headers=booked[1]).status_code == 200
    assert api.get("/api/me", headers=other_user[1]).status_code == 401


def test_a_sandbox_is_never_asked_for_a_code(api, vault_db_url):
    sandbox = new_user(vault_db_url, anonymous=True)
    assert api.get("/api/me", headers=sandbox[1]).status_code == 200


class RefusingConnection:
    """A connection whose every statement fails with `error`."""

    def __init__(self, error):
        self.error = error

    def execute(self, *args, **kwargs):
        raise self.error


@pytest.mark.parametrize("failure", [
    "unavailable", "connection-lost", "missing-function", "missing-privilege",
], ids=lambda f: f)
def test_a_missing_or_unreadable_check_fails_closed(api, booked, monkeypatch, failure):
    errors = {
        "connection-lost": psycopg.OperationalError("server closed the connection"),
        "missing-function": psycopg.errors.UndefinedFunction("function public.has_verified_factor does not exist"),
        "missing-privilege": psycopg.errors.InsufficientPrivilege("permission denied for function has_verified_factor"),
    }

    @contextmanager
    def user_tx(user_id):
        if failure == "unavailable":
            raise db.Unavailable("down")
        yield RefusingConnection(errors[failure])

    monkeypatch.setattr(me.db, "user_tx", user_tx)
    response = api.get("/api/me", headers=booked[1])
    assert response.status_code == 503 and response.json() == {"detail": "the database is unavailable"}
    assert "has_verified_factor" not in response.text


def test_the_factor_check_is_callable_by_the_api_role_only(vault_db_url, bl_api_url):
    stranger = uuid.uuid4()
    with psycopg.connect(bl_api_url, autocommit=True) as conn:
        assert conn.execute("select public.has_verified_factor(%s)", (stranger,)).fetchone() == (False,)
    for role in ("anon", "authenticated"):
        with psycopg.connect(vault_db_url, autocommit=True) as conn:
            allowed = conn.execute("select has_function_privilege(%s, 'public.has_verified_factor(uuid)', 'execute')",
                                   (role,)).fetchone()[0]
        assert allowed is False, role


# --- limits and failures ---


def test_rate_limit_is_per_user(api, user, other_user, monkeypatch):
    monkeypatch.setattr(me, "RATE_LIMIT", 5)
    statuses = [api.get("/api/me", headers=user[1]).status_code for _ in range(7)]
    assert statuses == [200] * 5 + [429] * 2
    assert api.get("/api/me", headers=other_user[1]).status_code == 200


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


def test_a_book_that_cannot_be_computed_is_a_fixed_500(api, booked, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("password=hunter2 host=db.internal")

    monkeypatch.setattr(vault, "views", boom)
    response = api.get("/api/me/views", headers=booked[1])
    assert response.status_code == 500
    assert response.json() == {"detail": "the book could not be computed"}


def test_an_engine_failure_is_logged_by_type_and_user_never_by_message(api, booked, monkeypatch, caplog):
    narration = 'Buy "NARRATION-SECRET-4711" on Alpha'

    def boom(*args, **kwargs):
        raise RuntimeError(narration)

    def unloadable(*args, **kwargs):
        raise vault.BookError(narration)

    monkeypatch.setattr(vault, "views", boom)
    monkeypatch.setattr(vault, "append", unloadable)
    with caplog.at_level("ERROR", logger="backend.me"):
        assert api.get("/api/me/views", headers=booked[1]).status_code == 500
        version = book_version(api, booked[1])
        assert api.post("/api/me/drafts", json={"draft": BUY, "base_version": version},
                        headers=booked[1]).status_code == 500
    assert "NARRATION-SECRET-4711" not in caplog.text
    lines = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert len(lines) == 2
    assert all(str(booked[0]) in line for line in lines)
    assert "RuntimeError" in lines[0] and "BookError" in lines[1]


def test_validation_errors_do_not_echo_the_submitted_value(api, booked):
    secret = "SUPER-SECRET-VALUE"
    headers = booked[1]
    for response in (
        api.post("/api/me/book", json={"kind": secret}, headers=headers),
        api.post("/api/me/drafts", json={"draft": PRICE, "base_version": secret}, headers=headers),
        api.put("/api/me/preferences", json={"retention": secret}, headers=headers),
        api.put("/api/me/preferences", json={secret: 1}, headers=headers),
        api.request("DELETE", "/api/me", headers=headers, content=json.dumps({"confirm": secret})),
    ):
        assert response.status_code == 422 and secret not in response.text


# --- deleting the account ---


@pytest.fixture
def auth_admin(vault_db_url, monkeypatch):
    """Supabase Auth's admin API: records the rows and keys each user still had when it was
    called, then removes the auth user as the real service does."""
    calls = []

    def delete(user_id):
        calls.append({"user": user_id, "rows": row_counts(vault_db_url, user_id),
                      "keys": sorted(kv.client().keys(f"bl:*{user_id}*"))})
        raw(vault_db_url, "delete from auth.users where id = %s returning id", user_id)

    monkeypatch.setattr(me, "delete_auth_user", delete)
    return calls


def delete_account(api, headers, confirm="DELETE"):
    return api.request("DELETE", "/api/me", json={"confirm": confirm}, headers=headers)


def populate(api, headers, user_id, redis_server):
    """Rows in every table and keys in Redis for one user."""
    api.post("/api/me/book", json={"kind": "demo"}, headers=headers)
    api.put("/api/me/settings", json=own_settings(api, headers), headers=headers)
    api.put("/api/me/preferences", json={"retention": "forever"}, headers=headers)
    with db.user_tx(user_id) as conn:
        store = Store(conn, user_id)
        conversation = uuid.uuid4()
        store.save_conversation(conversation, [{"role": "user", "content": "hello"}], "forever")
        store.add_proposal(conversation, "toolu_1", PRICE, {"kind": "price"}, 1)
    redis_server.set(f"bl:views:{user_id}:1:h", "{}")


def test_delete_leaves_no_rows_keys_or_auth_user(api, user, other_user, auth_admin, vault_db_url, redis_server):
    populate(api, user[1], user[0], redis_server)
    populate(api, other_user[1], other_user[0], redis_server)
    assert all(row_counts(vault_db_url, user[0]).values())
    response = delete_account(api, user[1])
    assert response.status_code == 204 and response.content == b""
    assert len(auth_admin) == 1 and auth_admin[0]["user"] == user[0]
    assert not any(auth_admin[0]["rows"].values()), "rows are removed before the auth user"
    assert auth_admin[0]["keys"] == [], "keys are removed before the auth user"
    assert not any(row_counts(vault_db_url, user[0]).values())
    assert redis_server.keys(f"bl:*{user[0]}*") == []
    assert raw(vault_db_url, "select count(*) from auth.users where id = %s", user[0]) == [(0,)]
    assert all(row_counts(vault_db_url, other_user[0]).values())
    assert redis_server.keys(f"bl:*{other_user[0]}*") != []
    assert raw(vault_db_url, "select count(*) from auth.users where id = %s", other_user[0]) == [(1,)]


@pytest.mark.parametrize("confirm", ["delete", "Delete", "", "DELETE ", None, True])
def test_delete_needs_the_exact_confirmation(api, user, auth_admin, vault_db_url, confirm):
    api.post("/api/me/book", json={"kind": "demo"}, headers=user[1])
    assert delete_account(api, user[1], confirm).status_code == 422
    assert api.request("DELETE", "/api/me", headers=user[1]).status_code == 422
    assert auth_admin == [] and row_counts(vault_db_url, user[0])["books"] == 1


def test_delete_when_the_auth_call_fails_is_503_and_a_retry_finishes(api, user, auth_admin, vault_db_url, monkeypatch):
    api.post("/api/me/book", json={"kind": "demo"}, headers=user[1])
    working = me.delete_auth_user

    def failing(user_id):
        raise me.AuthDeletionFailed("status 500")

    monkeypatch.setattr(me, "delete_auth_user", failing)
    response = delete_account(api, user[1])
    assert response.status_code == 503
    assert response.json() == {"detail": "the data is deleted but the sign-in could not be removed: repeat the request"}
    assert not any(row_counts(vault_db_url, user[0]).values())
    assert raw(vault_db_url, "select count(*) from auth.users where id = %s", user[0]) == [(1,)]
    monkeypatch.setattr(me, "delete_auth_user", working)
    assert delete_account(api, user[1]).status_code == 204
    assert raw(vault_db_url, "select count(*) from auth.users where id = %s", user[0]) == [(0,)]


@pytest.mark.parametrize("missing", ["DATABASE_ADMIN_URL", "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_URL"])
def test_delete_is_refused_before_touching_anything_when_it_cannot_finish(api, user, auth_admin, vault_db_url,
                                                                          monkeypatch, missing):
    api.post("/api/me/book", json={"kind": "demo"}, headers=user[1])
    monkeypatch.delenv(missing)
    response = delete_account(api, user[1])
    assert response.status_code == 503
    assert response.json() == {"detail": "account deletion is not configured on this server"}
    assert auth_admin == [] and row_counts(vault_db_url, user[0])["books"] == 1


def test_delete_when_redis_fails_is_503_and_a_retry_finishes(api, user, auth_admin, vault_db_url, monkeypatch):
    api.post("/api/me/book", json={"kind": "demo"}, headers=user[1])
    working = kv.delete_user_keys

    def broken(user_id):
        raise redis.ConnectionError("redis://secret-host:6379 is down")

    monkeypatch.setattr(kv, "delete_user_keys", broken)
    response = delete_account(api, user[1])
    assert response.status_code == 503 and "secret-host" not in response.text
    assert response.json() == {"detail": "the data is deleted but its cached keys could not be removed: repeat the request"}
    assert not any(row_counts(vault_db_url, user[0]).values())
    assert auth_admin == []
    assert raw(vault_db_url, "select count(*) from auth.users where id = %s", user[0]) == [(1,)]
    monkeypatch.setattr(kv, "delete_user_keys", working)
    assert delete_account(api, user[1]).status_code == 204
    assert raw(vault_db_url, "select count(*) from auth.users where id = %s", user[0]) == [(0,)]


def test_a_sandbox_can_be_deleted(api, vault_db_url, auth_admin):
    user_id, headers = new_user(vault_db_url, anonymous=True)
    api.get("/api/me", headers=headers)
    assert delete_account(api, headers).status_code == 204
    assert not any(row_counts(vault_db_url, user_id).values())


def test_request_after_account_deletion_recreates_nothing(api, user, auth_admin, vault_db_url):
    api.post("/api/me/book", json={"kind": "demo"}, headers=user[1])
    assert delete_account(api, user[1]).status_code == 204
    for method, path, body in [("get", "/api/me", None), ("get", "/api/me/activity", None),
                               ("post", "/api/me/book", {"kind": "demo"}),
                               ("put", "/api/me/preferences", {"retention": "30d"}),
                               ("get", "/api/me/export", None)]:
        response = api.request(method, path, headers=user[1], json=body)
        assert response.status_code == 401, path
        assert response.json() == {"detail": "this account no longer exists"}
    assert not any(row_counts(vault_db_url, user[0]).values())


def test_an_anonymous_request_after_deletion_creates_no_sandbox(api, vault_db_url, auth_admin, redis_server):
    user_id, headers = new_user(vault_db_url, anonymous=True)
    api.get("/api/me", headers=headers)
    delete_account(api, headers)
    [redis_server.delete(k) for k in redis_server.keys("bl:sandbox:*")]
    assert api.get("/api/me", headers=headers).status_code == 401
    assert not any(row_counts(vault_db_url, user_id).values())
    assert redis_server.keys("bl:sandbox:*") == []


# --- the Supabase admin call ---


class FakeResponse:
    def __init__(self, status):
        self.status_code = status
        self.is_success = 200 <= status < 300


def test_the_auth_user_is_deleted_through_the_admin_api(monkeypatch):
    seen = {}

    def delete(url, headers, timeout):
        seen.update(url=url, headers=headers, timeout=timeout)
        return FakeResponse(200)

    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL + "/")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setattr(httpx, "delete", delete)
    user_id = uuid.uuid4()
    me.delete_auth_user(user_id)
    assert seen["url"] == f"{SUPABASE_URL}/auth/v1/admin/users/{user_id}"
    assert seen["headers"] == {"apikey": "service-key", "Authorization": "Bearer service-key"}
    assert 0 < seen["timeout"] <= 10


@pytest.mark.parametrize("status, outcome", [(204, None), (404, None), (401, "status 401"), (500, "status 500")])
def test_the_admin_api_answer_decides_the_outcome(monkeypatch, status, outcome):
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setattr(httpx, "delete", lambda *a, **k: FakeResponse(status))
    if outcome is None:
        me.delete_auth_user(uuid.uuid4())
    else:
        with pytest.raises(me.AuthDeletionFailed, match=outcome):
            me.delete_auth_user(uuid.uuid4())


def test_an_unreachable_admin_api_fails_without_leaking_the_key(monkeypatch):
    def down(*args, **kwargs):
        raise httpx.ConnectError("could not reach https://service-key@project.example.test")

    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-key")
    monkeypatch.setattr(httpx, "delete", down)
    with pytest.raises(me.AuthDeletionFailed) as raised:
        me.delete_auth_user(uuid.uuid4())
    assert "service-key" not in str(raised.value)


def test_config_still_reports_auth(api, monkeypatch):
    monkeypatch.setenv("SUPABASE_ANON_KEY", "anon")
    assert api.get("/api/config").json()["auth"] is True
