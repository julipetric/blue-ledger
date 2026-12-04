"""Limits of the demo chat proxy: request rate per client address and a daily spend cap.

Keys (all in the Redis of backend/kv.py):

| key                                        | value                          | lifetime |
|--------------------------------------------|--------------------------------|----------|
| `bl:chat:rate:min:{address}:{epoch_minute}`| requests this minute           | 2 minutes |
| `bl:chat:rate:day:{address}:{utc_date}`    | requests this UTC day          | 2 days   |
| `bl:chat:spend:{utc_date}`                 | micro-USD reserved or spent    | 2 days   |

Money is an integer count of micro-USD. A price in USD per million tokens is therefore also
the micro-USD cost of one token.

Every limit fails closed: when Redis is missing or a Redis call fails, `reserve` raises
`Limited(503, ...)`, so no request is sent upstream without its limits having been counted.

Spend is reserved before a request is sent: `reserve` adds the request's worst case to the
day's counter with one atomic INCRBY and refuses when the new total is above the cap, so
concurrent requests can never jointly pass it. The reservation is then corrected to the
usage the upstream reported (`Reservation.settle`) or given back when the request never
reached the upstream (`Reservation.release`). A reservation that is neither settled nor
released stays counted in full.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

import redis

from backend import kv
from scripts import config

log = logging.getLogger(__name__)

PER_MINUTE = 10
PER_DAY = 100
MICRO = 1_000_000
RATE_MINUTE_TTL = 120
DAY_TTL = 2 * 24 * 3600


class Limited(Exception):
    """A request the limits refuse: the HTTP status to answer with, a message for the client
    and, when waiting helps, how many seconds to wait."""

    def __init__(self, status: int, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.retry_after = retry_after


def _now() -> datetime:
    return datetime.now(timezone.utc)


def demo_enabled() -> bool:
    """Whether every setting the proxy needs is present: key, cap, both prices and Redis.

    Creating the Redis client does not connect, so this never contacts the server.
    """
    if not (config.anthropic_api_key() and config.chat_daily_usd_cap()
            and config.chat_price_input() and config.chat_price_output()):
        return False
    try:
        return kv.client() is not None
    except Exception:  # an unusable REDIS_URL
        return False


def cap_micro() -> int:
    """The daily cap in micro-USD."""
    cap = config.chat_daily_usd_cap()
    if cap is None:
        raise Limited(503, "the demo assistant is not available")
    return int(cap * MICRO)


def _spend_key(day: str) -> str:
    return f"bl:chat:spend:{day}"


class Reservation:
    """Micro-USD counted against a day's cap for one request. `settle` and `release` act once."""

    def __init__(self, server: redis.Redis, key: str, micro_usd: int):
        self._server = server
        self._key = key
        self.reserved = micro_usd
        self._closed = False
        self._lock = threading.Lock()

    def _close(self) -> bool:
        with self._lock:
            if self._closed:
                return False
            self._closed = True
            return True

    def settle(self, micro_usd: int) -> None:
        """Correct the counter from the reserved amount to what the request actually cost.

        A Redis failure leaves the full reservation counted.
        """
        if not self._close():
            return
        delta = int(micro_usd) - self.reserved
        if delta == 0:
            return
        try:
            self._server.incrby(self._key, delta)
        except redis.RedisError:
            log.error("spend settlement failed; the reservation stays counted", exc_info=True)

    def release(self) -> None:
        """Give the whole reservation back: the request never reached the upstream."""
        if not self._close():
            return
        try:
            self._server.decrby(self._key, self.reserved)
        except redis.RedisError:
            log.error("spend release failed; the reservation stays counted", exc_info=True)


def _count(server: redis.Redis, key: str, ttl: int) -> int:
    pipe = server.pipeline()
    pipe.incr(key)
    pipe.expire(key, ttl)
    return pipe.execute()[0]


def reserve(address: str, micro_usd: int) -> Reservation:
    """Count one request of `address` and reserve `micro_usd` of today's spend.

    Raises `Limited` with 429 when the address is over its per-minute or per-day allowance or
    the reservation would take the day's spend above the cap, and with 503 when the limits
    cannot be checked.
    """
    server = kv.client()
    if server is None:
        raise Limited(503, "the demo assistant is not available")
    cap = cap_micro()
    now = _now()
    day = now.date().isoformat()
    try:
        if _count(server, f"bl:chat:rate:min:{address}:{int(now.timestamp() // 60)}", RATE_MINUTE_TTL) > PER_MINUTE:
            raise Limited(429, f"too many requests: limit is {PER_MINUTE} per minute", retry_after=60)
        if _count(server, f"bl:chat:rate:day:{address}:{day}", DAY_TTL) > PER_DAY:
            raise Limited(429, f"daily limit of {PER_DAY} requests reached")
        key = _spend_key(day)
        pipe = server.pipeline()
        pipe.incrby(key, micro_usd)
        pipe.expire(key, DAY_TTL)
        total = pipe.execute()[0]
        if total > cap:
            server.decrby(key, micro_usd)
            raise Limited(429, "the demo's daily budget is used up; try again tomorrow")
    except redis.RedisError as exc:
        log.error("chat limits unavailable: %s", type(exc).__name__)
        raise Limited(503, "the demo assistant is not available") from exc
    return Reservation(server, key, micro_usd)
