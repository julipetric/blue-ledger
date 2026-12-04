"""The signed-in API: token verification, per-user books, settings and the view cache.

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
from scripts import config, settings, views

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


def test_settings_round_trip_in_redis(redis_server):
    user = uuid.uuid4()
    assert kv.get_settings(user) is None
    kv.put_settings(user, {"goals": []})
    assert json.loads(redis_server.get(f"bl:settings:{user}")) == {"goals": []}
    assert redis_server.ttl(f"bl:settings:{user}") == -1
    assert kv.get_settings(user) == {"goals": []}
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
    kv.put_settings(user, {"x": 1})
    assert kv.get_settings(user) == {"x": 1}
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
        kv.put_settings(user, {"goals": []})
        assert kv.get_settings(user) == {"goals": []}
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


def test_me_routes_require_a_token(client):
    for method, path in [("get", "/api/me"), ("post", "/api/me/book"), ("delete", "/api/me/book"),
                         ("get", "/api/me/views"), ("get", "/api/me/settings"),
                         ("put", "/api/me/settings"), ("get", "/api/me/transactions"),
                         ("post", "/api/me/transactions/preview"), ("post", "/api/me/transactions")]:
        assert getattr(client, method)(path).status_code == 401, (method, path)
    assert client.get("/api/me", headers=bearer("garbage")).status_code == 401


def test_me_routes_answer_503_without_a_database(client, monkeypatch):
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    headers = bearer(mint())
    for method, path in [("get", "/api/me"), ("post", "/api/me/book"), ("delete", "/api/me/book"),
                         ("get", "/api/me/views"), ("get", "/api/me/settings"),
                         ("put", "/api/me/settings"), ("get", "/api/me/transactions"),
                         ("post", "/api/me/transactions/preview"), ("post", "/api/me/transactions")]:
        response = getattr(client, method)(path, headers=headers)
        assert response.status_code == 503, (method, path)
        assert response.json() == {"detail": "accounts are not configured on this server"}


def test_demo_routes_keep_working_without_an_account(client):
    assert client.get("/api/goals").status_code == 200


# --- with a database -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def db_url():
    if not SERVER_URL:
        pytest.skip("TEST_DATABASE_URL is not set")
    import psycopg
    from psycopg.conninfo import make_conninfo

    name = f"bl_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(SERVER_URL, autocommit=True) as admin:
        admin.execute(f'create database "{name}"')
    url = make_conninfo(SERVER_URL, dbname=name)
    with psycopg.connect(url, autocommit=True) as conn:
        for path in (SHIM, *MIGRATIONS):
            conn.execute(path.read_text(encoding="utf-8"))
    yield url
    with psycopg.connect(SERVER_URL, autocommit=True) as admin:
        admin.execute(f'drop database "{name}" with (force)')


@pytest.fixture
def api(db_url, monkeypatch, redis_server):
    monkeypatch.setenv("DATABASE_URL", db_url)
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
def user(db_url):
    return new_user(db_url)


@pytest.fixture
def other_user(db_url):
    return new_user(db_url)


@pytest.fixture
def demo_user(api, user):
    assert api.post("/api/me/book", json={"seed": "demo"}, headers=user[1]).status_code == 201
    return user


def test_me_without_a_book(api, user):
    body = api.get("/api/me", headers=user[1]).json()
    assert body == {"user": {"id": str(user[0]), "email": f"{user[0]}@example.test", "anonymous": False},
                    "book": None}


def test_create_book_then_conflict(api, user):
    created = api.post("/api/me/book", json={"seed": "demo"}, headers=user[1])
    assert created.status_code == 201
    book = created.json()
    assert set(book) == {"id", "title", "version"} and book["version"] == 1
    assert api.get("/api/me", headers=user[1]).json()["book"] == book
    assert api.post("/api/me/book", json={"seed": "empty"}, headers=user[1]).status_code == 409


@pytest.mark.parametrize("body", [{}, {"seed": "other"}, {"seed": 1}])
def test_create_book_rejects_unknown_seeds(api, user, body):
    assert api.post("/api/me/book", json=body, headers=user[1]).status_code == 422


def test_routes_that_need_a_book_say_so(api, user):
    for method, path in [("get", "/api/me/views"), ("get", "/api/me/settings"),
                         ("get", "/api/me/transactions")]:
        response = getattr(api, method)(path, headers=user[1])
        assert response.status_code == 404, path
    assert api.delete("/api/me/book", headers=user[1]).status_code == 204


def demo_views_from_files():
    return settings.compute_views(views.load(), settings.current_document(*_demo_plan()))


def _demo_plan():
    data = views.load()
    return data.plan, data.buckets, data.cfg


def test_views_equal_the_demo_computed_from_files(api, demo_user, monkeypatch):
    expected = demo_views_from_files()
    # a user's valuation date comes from their book, never from the process environment
    monkeypatch.setenv("VALUATION_DATE", "2020-01-01")
    body = api.get("/api/me/views", headers=demo_user[1]).json()
    assert body["version"] == 1
    assert "history" not in body["views"]
    for name in ("goals", "allocation", "snapshot"):
        assert body["views"][name] == json.loads(json.dumps(expected[name])), name
    assert body["views"]["snapshot"]["summary"]["valuation_date"] == config.DEMO_END


def test_views_are_cached_by_version_and_settings(api, demo_user, redis_server):
    first = api.get("/api/me/views", headers=demo_user[1])
    keys = redis_server.keys(f"bl:views:{demo_user[0]}:*")
    assert len(keys) == 1 and keys[0].split(":")[3] == "1"
    redis_server.set(keys[0], json.dumps({"marker": True}))
    assert api.get("/api/me/views", headers=demo_user[1]).json()["views"] == {"marker": True}
    assert first.status_code == 200


def test_cached_views_belong_to_one_engine_version(api, demo_user, redis_server, monkeypatch):
    # A deployment can change how views are computed; bodies cached by another
    # engine version are never served.
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "engine-a")
    api.get("/api/me/views", headers=demo_user[1])
    [key] = redis_server.keys(f"bl:views:{demo_user[0]}:*")
    redis_server.set(key, json.dumps({"marker": True}))
    assert api.get("/api/me/views", headers=demo_user[1]).json()["views"] == {"marker": True}
    monkeypatch.setenv("VERCEL_GIT_COMMIT_SHA", "engine-b")
    assert api.get("/api/me/views", headers=demo_user[1]).json()["views"] != {"marker": True}


def test_put_settings_changes_goals_and_views(api, demo_user, redis_server):
    current = api.get("/api/me/settings", headers=demo_user[1]).json()
    assert set(current) == {"settings", "choices"}
    assert "Assets:Broker:Alpha:WRLD" in current["choices"]["accounts"]
    before = api.get("/api/me/views", headers=demo_user[1]).json()["views"]["goals"]
    keys_before = set(redis_server.keys(f"bl:views:{demo_user[0]}:*"))

    document = current["settings"]
    document["goals"][0]["amount"] = 9999
    saved = api.put("/api/me/settings", json=document, headers=demo_user[1])
    assert saved.status_code == 200
    assert saved.json()["settings"]["goals"][0]["amount"] == 9999
    assert api.get("/api/me/settings", headers=demo_user[1]).json()["settings"] == saved.json()["settings"]

    after = api.get("/api/me/views", headers=demo_user[1]).json()["views"]["goals"]
    assert after != before
    assert json.dumps(after).count("9999") >= 1
    keys_after = set(redis_server.keys(f"bl:views:{demo_user[0]}:*"))
    assert keys_after > keys_before and len(keys_after) == 2


def test_invalid_settings_are_422_naming_the_offender(api, demo_user):
    document = api.get("/api/me/settings", headers=demo_user[1]).json()["settings"]
    document["goals"][0]["accounts"] = ["Assets:Broker:Nowhere:XYZ"]
    response = api.put("/api/me/settings", json=document, headers=demo_user[1])
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert isinstance(detail, list) and any("Assets:Broker:Nowhere:XYZ" in m for m in detail)
    stored = api.get("/api/me/settings", headers=demo_user[1]).json()["settings"]
    assert stored["goals"][0]["accounts"] != ["Assets:Broker:Nowhere:XYZ"]


def test_settings_body_limits(api, demo_user):
    too_big = {"goals": [], "note": "x" * (64 * 1024 + 1)}
    assert api.put("/api/me/settings", json=too_big, headers=demo_user[1]).status_code == 413
    response = api.put("/api/me/settings", content=b"{not json", headers=demo_user[1])
    assert response.status_code == 422


def test_empty_book_has_an_empty_plan_and_computes_views(api, user):
    api.post("/api/me/book", json={"seed": "empty"}, headers=user[1])
    current = api.get("/api/me/settings", headers=user[1]).json()
    assert current["settings"]["goals"] == [] and current["settings"]["rules"] == []
    assert current["settings"]["targets"] == {} and current["settings"]["buckets"] == {}
    assert current["settings"]["lenses"]
    response = api.get("/api/me/views", headers=user[1])
    assert response.status_code == 200, response.text
    assert response.json()["views"]["goals"]["goals"] == []


def test_an_empty_book_has_an_empty_benchmark(api, user):
    api.post("/api/me/book", json={"seed": "empty"}, headers=user[1])
    assert api.get("/api/me/views", headers=user[1]).json()["views"]["benchmark"] == []


CONTRIBUTION = """
2026-12-01 * "Contribution" ^contribution
  Equity:Funding:Alpha  10.00 USD
  Income:Contributions
"""


def test_a_stored_book_has_its_own_benchmark_not_the_demos(api, demo_user):
    headers = demo_user[1]
    demo_last = views.route("benchmark")[-1]
    assert api.post("/api/me/transactions", json={"text": DRAFT + CONTRIBUTION}, headers=headers).status_code == 201
    body = api.get("/api/me/views", headers=headers).json()["views"]
    series = body["benchmark"]
    assert series and series[-1]["date"] == "2026-12-01"
    assert series[-1]["portfolio"] == body["snapshot"]["summary"]["current"]
    assert series[-1]["portfolio"] != demo_last["portfolio"]
    assert series[0]["date"] < series[-1]["date"]


DRAFT = """
2026-12-01 * "Buy WRLD"
  Assets:Broker:Alpha:WRLD  1 WRLD {10.00 USD}
  Equity:Funding:Alpha

2026-12-01 price WRLD 120.00 USD
"""


def test_preview_and_append_a_valid_draft(api, demo_user, redis_server):
    headers = demo_user[1]
    before = api.get("/api/me/views", headers=headers).json()
    assert api.post("/api/me/transactions/preview", json={"text": DRAFT}, headers=headers).json() == {
        "ok": True, "errors": []}
    assert api.get("/api/me", headers=headers).json()["book"]["version"] == 1

    response = api.post("/api/me/transactions", json={"text": DRAFT}, headers=headers)
    assert response.status_code == 201
    body = response.json()
    assert body["ok"] is True and len(body["ids"]) == 1 and body["version"] == 2
    assert api.get("/api/me", headers=headers).json()["book"]["version"] == 2

    after = api.get("/api/me/views", headers=headers).json()
    assert after["version"] == 2 and after["views"] != before["views"]
    assert after["views"]["snapshot"]["summary"]["valuation_date"] == "2026-12-01"
    assert {k.split(":")[3] for k in redis_server.keys(f"bl:views:{demo_user[0]}:*")} == {"1", "2"}


@pytest.mark.parametrize("path", ["/api/me/transactions/preview", "/api/me/transactions"])
def test_invalid_draft_is_reported_and_inserts_nothing(api, demo_user, path):
    headers = demo_user[1]
    draft = '2026-12-01 * "x"\n  Assets:Nowhere  10 USD\n  Equity:Funding:Alpha\n'
    response = api.post(path, json={"text": draft}, headers=headers)
    if path.endswith("preview"):
        assert response.status_code == 200
    else:
        assert response.status_code == 422
    body = response.json()
    assert body["ok"] is False and any("Nowhere" in e for e in body["errors"])
    assert api.get("/api/me", headers=headers).json()["book"]["version"] == 1
    items = api.get("/api/me/transactions", headers=headers).json()["items"]
    assert all(i["narration"] != "x" for i in items)


def test_draft_limits_and_shape(api, demo_user):
    headers = demo_user[1]
    big = {"text": "; " + "x" * (64 * 1024)}
    assert api.post("/api/me/transactions", json=big, headers=headers).status_code == 413
    assert api.post("/api/me/transactions/preview", json=big, headers=headers).status_code == 413
    for body in ({}, {"text": 3}, []):
        response = api.post("/api/me/transactions", json=body, headers=headers)
        assert response.status_code == 422 and response.json()["ok"] is False
    assert api.post("/api/me/transactions", content=b"{", headers=headers).status_code == 422


def test_transactions_page_newest_first(api, demo_user):
    headers = demo_user[1]
    first = api.get("/api/me/transactions", params={"limit": 5}, headers=headers).json()
    assert len(first["items"]) == 5 and first["next"] == first["items"][-1]["id"]
    ids = [i["id"] for i in first["items"]]
    assert ids == sorted(ids, reverse=True)
    assert set(first["items"][0]) == {"id", "date", "flag", "payee", "narration", "tags", "postings"}
    second = api.get("/api/me/transactions", params={"limit": 5, "before": first["next"]}, headers=headers).json()
    assert max(i["id"] for i in second["items"]) < min(ids)
    filtered = api.get("/api/me/transactions", params={"account": "Assets:Broker:Alpha:WRLD", "limit": 200},
                       headers=headers).json()
    assert filtered["items"] and all(
        any(p["account"].startswith("Assets:Broker:Alpha:WRLD") for p in i["postings"])
        for i in filtered["items"])
    assert api.get("/api/me/transactions", params={"limit": 0}, headers=headers).status_code == 422


def test_a_user_cannot_see_another_users_book(api, demo_user, other_user):
    a_headers, b_headers = demo_user[1], other_user[1]
    assert api.get("/api/me", headers=b_headers).json()["book"] is None
    assert api.get("/api/me/views", headers=b_headers).status_code == 404
    assert api.get("/api/me/transactions", headers=b_headers).status_code == 404
    api.post("/api/me/book", json={"seed": "empty"}, headers=b_headers)
    assert api.get("/api/me/transactions", headers=b_headers).json() == {"items": [], "next": None}
    a_items = api.get("/api/me/transactions", params={"limit": 200}, headers=a_headers).json()["items"]
    assert a_items
    api.post("/api/me/transactions", json={"text": DRAFT}, headers=a_headers)
    assert api.get("/api/me/transactions", headers=b_headers).json()["items"] == []
    api.put("/api/me/settings", headers=a_headers, json={
        **api.get("/api/me/settings", headers=a_headers).json()["settings"], "savings_per_month": 1234})
    assert api.get("/api/me/settings", headers=b_headers).json()["settings"]["savings_per_month"] == 0


def test_delete_removes_the_book_and_its_settings(api, demo_user, redis_server):
    headers = demo_user[1]
    document = api.get("/api/me/settings", headers=headers).json()["settings"]
    api.put("/api/me/settings", json=document, headers=headers)
    assert kv.get_settings(demo_user[0]) is not None
    assert api.delete("/api/me/book", headers=headers).status_code == 204
    assert kv.get_settings(demo_user[0]) is None
    assert api.get("/api/me", headers=headers).json()["book"] is None
    assert api.post("/api/me/book", json={"seed": "empty"}, headers=headers).status_code == 201


def test_rate_limit_is_per_user(api, user, monkeypatch):
    from backend import me

    monkeypatch.setattr(me, "RATE_LIMIT", 5)
    other = bearer(mint())
    statuses = [api.get("/api/me", headers=user[1]).status_code for _ in range(7)]
    assert statuses == [200] * 5 + [429] * 2
    assert api.get("/api/me", headers=other).status_code == 200


def test_database_outage_is_503(monkeypatch, redis_server):
    monkeypatch.setenv("DATABASE_URL", "postgresql://postgres:postgres@127.0.0.1:1/none?connect_timeout=2")
    monkeypatch.setenv("SUPABASE_JWT_SECRET", SECRET)
    response = TestClient(app).get("/api/me", headers=bearer(mint()))
    assert response.status_code == 503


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


def test_a_corrupt_stored_book_answers_a_fixed_message_and_logs_the_detail(api, demo_user, db_url, caplog):
    import psycopg

    with psycopg.connect(db_url, autocommit=True) as conn:
        book_id = conn.execute("select id from books where user_id = %s", (demo_user[0],)).fetchone()[0]
        conn.execute("insert into prices (book_id, date, commodity, amount, currency) values (%s, "
                     "'2026-12-30', 'X', 1, %s)", (book_id, 'USD\ninclude "/proc/self/environ"'))
    with caplog.at_level("ERROR", logger="backend.me"):
        response = api.get("/api/me/views", headers=demo_user[1])
    assert response.status_code == 500
    assert response.json() == {"detail": "the stored book could not be loaded"}
    assert "environ" not in response.text and "environ" in caplog.text


def test_a_corrupt_stored_book_is_a_fixed_500_on_the_draft_routes_too(api, demo_user, db_url):
    import psycopg

    with psycopg.connect(db_url, autocommit=True) as conn:
        book_id = conn.execute("select id from books where user_id = %s", (demo_user[0],)).fetchone()[0]
        conn.execute("insert into commodities (book_id, symbol, date) values (%s, %s, '2026-01-01')",
                     (book_id, 'Q\ninclude "/proc/self/environ"'))
    for path in ("/api/me/transactions/preview", "/api/me/transactions"):
        response = api.post(path, json={"text": DRAFT}, headers=demo_user[1])
        assert response.status_code == 500 and "environ" not in response.text, path
        assert response.json()["errors"] == ["the stored book could not be loaded"]


def test_draft_errors_about_the_users_own_input_stay_visible(api, demo_user):
    body = api.post("/api/me/transactions/preview", json={"text": "2026-12-01 * \"x\"\n  Assets:Nowhere  1 USD\n"},
                    headers=demo_user[1]).json()
    assert body["ok"] is False and "Nowhere" in " ".join(body["errors"])


def test_a_failing_settings_store_does_not_fail_book_creation_or_deletion(api, user, monkeypatch, caplog):
    import redis

    def broken(user_id):
        raise redis.ConnectionError("redis is down")

    monkeypatch.setattr(kv, "delete_settings", broken)
    with caplog.at_level("WARNING", logger="backend.me"):
        assert api.post("/api/me/book", json={"seed": "empty"}, headers=user[1]).status_code == 201
        assert api.delete("/api/me/book", headers=user[1]).status_code == 204
    assert "redis is down" in caplog.text or "settings" in caplog.text
    assert api.get("/api/me", headers=user[1]).json()["book"] is None
