"""Redis: per-user encrypted settings, the demo's computed-view cache, request rate limits and
the demo chat's counters (backend/chat_limits.py, which fails closed where this module degrades).

Keys:

| key                                     | value                              | lifetime  |
|-----------------------------------------|------------------------------------|-----------|
| `bl:settings:{user_id}`                 | settings ciphertext (opaque text)  | permanent |
| `bl:views:demo:{engine}:{hash}`         | views of the bundled demo (JSON)   | 1 hour    |
| `bl:rate:{key}:{epoch_minute}`          | request counter                    | 2 minutes |
| `bl:chat:rate:min:{address}:{epoch_minute}` | demo chat request counter      | 2 minutes |
| `bl:chat:rate:day:{address}:{utc_date}` | demo chat request counter          | 2 days    |
| `bl:chat:spend:{utc_date}`              | demo chat micro-USD reserved or spent | 2 days |

A user's settings are an opaque `v1.` ciphertext the server never interprets. `{hash}` is the
sha256 of a demo settings document in canonical JSON, so a demo view body is reused only for
the same engine (the deployed commit) and the same document: the demo is fixed per
deployment.

The client is created on first use from `REDIS_URL` (or `KV_URL`). With no Redis URL the
service still runs, for local work: settings live in a dict of this process (lost on
restart, not shared between workers), the view cache never hits and the rate limit never
trips; a warning is logged once. A cache or rate-limit call that fails because Redis is
unreachable degrades the same way (the request is served uncached and unlimited), whereas
settings, which are data, raise.

`_client` is the module-level client; tests assign a `fakeredis.FakeRedis` to it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid

import redis

from scripts import config

log = logging.getLogger(__name__)

VIEWS_TTL = 3600
RATE_TTL = 120
SOCKET_TIMEOUT = 5

_client: redis.Redis | None = None
_memory_settings: dict[str, str] = {}
_warned = False


def client() -> redis.Redis | None:
    """The shared Redis client, or None when no Redis URL is configured."""
    global _client, _warned
    if _client is None:
        url = config.redis_url()
        if not url:
            if not _warned:
                _warned = True
                log.warning("REDIS_URL is not set: settings are kept in memory, views are not "
                            "cached and requests are not rate limited")
            return None
        _client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=SOCKET_TIMEOUT,
                                       socket_connect_timeout=SOCKET_TIMEOUT)
    return _client


def settings_hash(doc: dict) -> str:
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _settings_key(user_id: uuid.UUID | str) -> str:
    return f"bl:settings:{user_id}"


def get_settings(user_id) -> str | None:
    """The user's settings ciphertext, or None when none is stored."""
    server = client()
    if server is None:
        return _memory_settings.get(str(user_id))
    return server.get(_settings_key(user_id)) or None


def put_settings(user_id, ciphertext: str) -> None:
    server = client()
    if server is None:
        _memory_settings[str(user_id)] = ciphertext
    else:
        server.set(_settings_key(user_id), ciphertext)


def delete_settings(user_id) -> None:
    server = client()
    if server is None:
        _memory_settings.pop(str(user_id), None)
    else:
        server.delete(_settings_key(user_id))


def _views_key(user_id, version: int | str, doc_hash: str) -> str:
    return f"bl:views:{user_id}:{version}:{doc_hash}"


def get_cached_views(user_id, version: int | str, doc_hash: str) -> dict | None:
    server = client()
    if server is None:
        return None
    try:
        raw = server.get(_views_key(user_id, version, doc_hash))
    except redis.RedisError:
        log.warning("view cache read failed", exc_info=True)
        return None
    return json.loads(raw) if raw else None


def put_cached_views(user_id, version: int | str, doc_hash: str, views: dict, ttl: int = VIEWS_TTL) -> None:
    server = client()
    if server is None:
        return
    try:
        server.set(_views_key(user_id, version, doc_hash), json.dumps(views), ex=ttl)
    except redis.RedisError:
        log.warning("view cache write failed", exc_info=True)


def hit_rate_limit(key: str, limit: int = 60) -> bool:
    """Count one request of `key` in the current minute; True when it exceeds `limit`."""
    server = client()
    if server is None:
        return False
    counter = f"bl:rate:{key}:{int(time.time() // 60)}"
    try:
        pipe = server.pipeline()
        pipe.incr(counter)
        pipe.expire(counter, RATE_TTL)
        count = pipe.execute()[0]
    except redis.RedisError:
        log.warning("rate limit check failed", exc_info=True)
        return False
    return count > limit
