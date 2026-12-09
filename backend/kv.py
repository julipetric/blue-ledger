"""Redis: the demo's computed-view cache, request rate limits, the sandbox-creation counter and
the assistant's counters (backend/chat_limits.py, which fails closed where this module degrades).

Keys:

| key                                     | value                              | lifetime  |
|-----------------------------------------|------------------------------------|-----------|
| `bl:views:demo:{engine}:{hash}`         | views of the bundled demo (JSON)   | 1 hour    |
| `bl:rate:{key}:{epoch_minute}`          | request counter                    | 2 minutes |
| `bl:sandbox:{address}:{utc_date}`       | sandboxes created from an address  | 2 days    |
| `bl:chat:spend:{utc_date}`              | assistant micro-USD reserved or spent | 2 days |
| `bl:chat:questions:{user}:{utc_date}`   | questions the assistant accepted   | 2 days    |
| `bl:chat:declined:{user}:{utc_date}`    | messages the guard declined        | 2 days    |

`{hash}` is the sha256 of a demo settings document in canonical JSON, so a demo view body is
reused only for the same engine (the deployed commit) and the same document: the demo is
fixed per deployment. Nothing a user stored is kept here; a key that belongs to one user
carries the user's id, which is how `delete_user_keys` finds them.

The client is created on first use from `REDIS_URL` (or `KV_URL`). With no Redis URL the
service still runs, for local work: the view cache never hits and the request rate limit
never trips; a warning is logged once. A cache or rate-limit call that fails because Redis
is unreachable degrades the same way (the request is served uncached and unlimited). The
sandbox counter is an abuse limit and fails closed: without Redis it raises `Unavailable`.

`_client` is the module-level client; tests assign a `fakeredis.FakeRedis` to it.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from datetime import datetime, timezone

import redis

from scripts import config

log = logging.getLogger(__name__)

VIEWS_TTL = 3600
RATE_TTL = 120
SANDBOX_TTL = 2 * 86400
SOCKET_TIMEOUT = 5

_client: redis.Redis | None = None
_warned = False


class Unavailable(RuntimeError):
    """A limit that must hold could not be checked because Redis is not reachable."""


def client() -> redis.Redis | None:
    """The shared Redis client, or None when no Redis URL is configured."""
    global _client, _warned
    if _client is None:
        url = config.redis_url()
        if not url:
            if not _warned:
                _warned = True
                log.warning("REDIS_URL is not set: views are not cached and "
                            "requests are not rate limited")
            return None
        _client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=SOCKET_TIMEOUT,
                                       socket_connect_timeout=SOCKET_TIMEOUT)
    return _client


def settings_hash(doc: dict) -> str:
    canonical = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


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


def sandbox_creations(address: str) -> int:
    """Count one sandbox created from `address` today (UTC) and return how many that makes.

    Raises `Unavailable` when Redis is not configured or does not answer: a creation limit
    that cannot be checked refuses the creation.
    """
    server = client()
    if server is None:
        raise Unavailable("no Redis configured")
    counter = f"bl:sandbox:{address}:{datetime.now(timezone.utc).date().isoformat()}"
    try:
        pipe = server.pipeline()
        pipe.incr(counter)
        pipe.expire(counter, SANDBOX_TTL)
        return pipe.execute()[0]
    except (redis.RedisError, OSError) as exc:
        raise Unavailable("Redis did not answer") from exc


def delete_user_keys(user_id) -> None:
    """Delete every key that carries the user's id. Raises the Redis error when it fails."""
    server = client()
    if server is None:
        return
    keys = list(server.scan_iter(match=f"bl:*{user_id}*", count=500))
    if keys:
        server.delete(*keys)
