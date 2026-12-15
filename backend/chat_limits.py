"""Limits of the assistant: a global daily spend cap and per-user daily quotas.

Keys (all in the Redis of backend/kv.py; the ones that carry a user id are removed with the
account by `kv.delete_user_keys`):

| key                                  | value                              | lifetime |
|--------------------------------------|------------------------------------|----------|
| `bl:chat:spend:{utc_date}`           | micro-USD reserved or spent        | 2 days   |
| `bl:chat:questions:{user}:{utc_date}`| questions the guard accepted       | 2 days   |
| `bl:chat:declined:{user}:{utc_date}` | messages the guard declined        | 2 days   |
| `bl:chat:decisions:{user}:{utc_date}`| Record and Discard continuations   | 2 days   |

Money is an integer count of micro-USD. A price in USD per million tokens is therefore also
the micro-USD cost of one token.

Quotas: an account may ask QUESTIONS_PER_DAY questions a UTC day and a sandbox
SANDBOX_QUESTIONS_PER_DAY; a user whose messages the guard declined DECLINED_PER_DAY times
that day is refused further messages without a classifier call. Every Record or Discard
continues the conversation with a model request, so each counts against DECISIONS_PER_DAY
(an account) or SANDBOX_DECISIONS_PER_DAY (a sandbox) a UTC day.

Every limit fails closed: when Redis is missing or a Redis call fails, the check raises
`Limited(503, ...)`, so no request is sent upstream without its limits having been counted.

Spend is reserved before each request to the model provider: `reserve` adds the request's worst
case to the day's counter with one atomic INCRBY and refuses when the new total is above the cap,
so concurrent requests can never jointly pass it. The reservation is then corrected to the
usage the provider reported (`Reservation.settle`) or given back when the request generated
nothing (`Reservation.release`). A reservation that is neither settled nor
released stays counted in full.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone

import redis

from backend import kv
from backend.agent.categories import CONSENT_PROVIDER
from scripts import config

log = logging.getLogger(__name__)

QUESTIONS_PER_DAY = 50
SANDBOX_QUESTIONS_PER_DAY = 20
DECLINED_PER_DAY = 20
DECISIONS_PER_DAY = 100
SANDBOX_DECISIONS_PER_DAY = 40
MICRO = 1_000_000
DAY_TTL = 2 * 24 * 3600

NOT_AVAILABLE = "the assistant is not available"
BUDGET_USED_UP = "the assistant's daily budget is used up; try again tomorrow"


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


def enabled() -> bool:
    """Whether every setting the assistant needs is present: a known provider that is the one
    the consent text names (CONSENT_PROVIDER), its key, the cap, the prices of the assistant model
    and of the guard model, and Redis.

    Creating the Redis client does not connect, so this never contacts the server.
    """
    if config.llm_provider() is None or config.llm_provider_name() != CONSENT_PROVIDER:
        return False
    if not (config.llm_api_key() and config.chat_daily_usd_cap()
            and config.chat_price_input() and config.chat_price_output()
            and config.guard_price_input() and config.guard_price_output()):
        return False
    try:
        return kv.client() is not None
    except Exception:  # an unusable REDIS_URL
        return False


def cap_micro() -> int:
    """The daily cap in micro-USD."""
    cap = config.chat_daily_usd_cap()
    if cap is None:
        raise Limited(503, NOT_AVAILABLE)
    return int(cap * MICRO)


def _spend_key(day: str) -> str:
    return f"bl:chat:spend:{day}"


def _seconds_to_midnight(now: datetime) -> int:
    midnight = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((midnight - now).total_seconds()) + 1


def _server() -> redis.Redis:
    server = kv.client()
    if server is None:
        raise Limited(503, NOT_AVAILABLE)
    return server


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


def reserve(user_key: str, micro_usd: int) -> Reservation:
    """Reserve `micro_usd` of today's spend for a request of `user_key`.

    Raises `Limited` with 429 when the reservation would take the day's spend above the cap
    and with 503 when the cap cannot be checked.
    """
    server = _server()
    cap = cap_micro()
    day = _now().date().isoformat()
    key = _spend_key(day)
    try:
        pipe = server.pipeline()
        pipe.incrby(key, micro_usd)
        pipe.expire(key, DAY_TTL)
        total = pipe.execute()[0]
        if total > cap:
            server.decrby(key, micro_usd)
            log.warning("the daily spend cap refused a request of user %s", user_key)
            raise Limited(429, BUDGET_USED_UP)
    except (redis.RedisError, OSError) as exc:
        log.error("chat limits unavailable: %s", type(exc).__name__)
        raise Limited(503, NOT_AVAILABLE) from exc
    return Reservation(server, key, micro_usd)


def _user_key(kind: str, user_key: str, now: datetime) -> str:
    return f"bl:chat:{kind}:{user_key}:{now.date().isoformat()}"


def check_declined(user_key: str) -> None:
    """Raise `Limited(429)` when the user's messages were declined DECLINED_PER_DAY times
    today; nothing is counted."""
    now = _now()
    try:
        declined = int(_server().get(_user_key("declined", user_key, now)) or 0)
    except (redis.RedisError, OSError) as exc:
        log.error("chat quotas unavailable: %s", type(exc).__name__)
        raise Limited(503, NOT_AVAILABLE) from exc
    if declined >= DECLINED_PER_DAY:
        raise Limited(429, "too many declined messages today; try again tomorrow",
                      retry_after=_seconds_to_midnight(now))


def count_declined(user_key: str) -> None:
    """Count one declined message of the user."""
    now = _now()
    key = _user_key("declined", user_key, now)
    try:
        pipe = _server().pipeline()
        pipe.incr(key)
        pipe.expire(key, DAY_TTL)
        pipe.execute()
    except (redis.RedisError, OSError) as exc:
        log.error("chat quotas unavailable: %s", type(exc).__name__)
        raise Limited(503, NOT_AVAILABLE) from exc


def _quota_message(limit: int, noun: str) -> str:
    return f"daily limit of {limit} {noun} reached"


def check_questions(user_key: str, sandbox: bool) -> None:
    """Raise `Limited(429)` when the user already asked the day's quota of questions;
    nothing is counted."""
    now = _now()
    limit = SANDBOX_QUESTIONS_PER_DAY if sandbox else QUESTIONS_PER_DAY
    try:
        asked = int(_server().get(_user_key("questions", user_key, now)) or 0)
    except (redis.RedisError, OSError) as exc:
        log.error("chat quotas unavailable: %s", type(exc).__name__)
        raise Limited(503, NOT_AVAILABLE) from exc
    if asked >= limit:
        raise Limited(429, _quota_message(limit, "questions"), retry_after=_seconds_to_midnight(now))


def _count_daily(kind: str, user_key: str, limit: int, noun: str) -> None:
    now = _now()
    key = _user_key(kind, user_key, now)
    server = _server()
    try:
        pipe = server.pipeline()
        pipe.incr(key)
        pipe.expire(key, DAY_TTL)
        count = pipe.execute()[0]
        if count > limit:
            server.decr(key)
            raise Limited(429, _quota_message(limit, noun), retry_after=_seconds_to_midnight(now))
    except (redis.RedisError, OSError) as exc:
        log.error("chat quotas unavailable: %s", type(exc).__name__)
        raise Limited(503, NOT_AVAILABLE) from exc


def count_question(user_key: str, sandbox: bool) -> None:
    """Count one accepted question of the user; `Limited(429)` when it is beyond the day's
    quota (the refused question is not counted)."""
    limit = SANDBOX_QUESTIONS_PER_DAY if sandbox else QUESTIONS_PER_DAY
    _count_daily("questions", user_key, limit, "questions")


def count_decision(user_key: str, sandbox: bool) -> None:
    """Count one Record or Discard of the user; `Limited(429)` when it is beyond the day's
    quota (the refused decision is not counted)."""
    limit = SANDBOX_DECISIONS_PER_DAY if sandbox else DECISIONS_PER_DAY
    _count_daily("decisions", user_key, limit, "decisions")
