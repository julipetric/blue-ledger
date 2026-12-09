"""Bearer-token authentication for the signed-in API.

`current_user` is a FastAPI dependency that turns `Authorization: Bearer <jwt>` into a
`User`, or answers 401. The tokens are Supabase Auth access tokens:

* An asymmetric token (RS256 or ES256) is verified against the project's JWKS at
  `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`. The `PyJWKClient` is created once per
  process; it downloads the key set with a short timeout and keeps it for JWKS_LIFESPAN
  seconds. A `kid` the key set does not contain makes the client download the set again, so
  an unknown `kid` is remembered for UNKNOWN_KID_SECONDS and answered 401 without a download
  (at most MAX_UNKNOWN_KIDS are remembered). A key set that cannot be downloaded answers 503.
* An HS256 token is verified with `SUPABASE_JWT_SECRET`; without a configured secret it is
  rejected.

The token's `aal` claim is kept on the `User`. Whether a user's second factor was entered is
decided by the routes that read data (backend/me.py).

Error responses carry fixed messages; the library's own text is logged, never returned.

Only those algorithms are accepted, so an unsigned token, or an HS256 token signed with a
public key, never verifies. The audience must be `authenticated` and the token must carry
`exp` and a `sub` that is a UUID.

`_jwks_client` is the process-wide JWKS client; tests assign an object with a
`get_signing_key_from_jwt(token)` method to it.
"""

from __future__ import annotations

import logging
import time
import uuid
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request

from scripts import config

AUDIENCE = "authenticated"
ASYMMETRIC = ("RS256", "ES256")
LEEWAY_SECONDS = 10
JWKS_TIMEOUT_SECONDS = 3
JWKS_LIFESPAN_SECONDS = 300
UNKNOWN_KID_SECONDS = 60
MAX_UNKNOWN_KIDS = 1000

log = logging.getLogger(__name__)

_jwks_client = None
# kid -> time until which the key set is known not to contain it
_unknown_kids: dict[str, float] = {}


def _now() -> float:
    return time.monotonic()


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    email: str | None
    anonymous: bool
    # The token's authenticator assurance level: `aal2` once a second factor was entered.
    aal: str | None = None


def jwks_url() -> str | None:
    base = config.supabase_url()
    return f"{base.rstrip('/')}/auth/v1/.well-known/jwks.json" if base else None


def jwks_client():
    """The process-wide JWKS client, created on first use; None when no Supabase URL is set."""
    global _jwks_client
    if _jwks_client is None:
        url = jwks_url()
        if url is None:
            return None
        _jwks_client = jwt.PyJWKClient(url, timeout=JWKS_TIMEOUT_SECONDS, lifespan=JWKS_LIFESPAN_SECONDS)
    return _jwks_client


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


def _remember_unknown(kid: str, now: float) -> None:
    """Remember `kid` as absent from the key set; the memory never exceeds MAX_UNKNOWN_KIDS."""
    if len(_unknown_kids) >= MAX_UNKNOWN_KIDS:
        for key in [k for k, until in _unknown_kids.items() if until <= now]:
            del _unknown_kids[key]
    while len(_unknown_kids) >= MAX_UNKNOWN_KIDS:
        del _unknown_kids[next(iter(_unknown_kids))]
    _unknown_kids[kid] = now + UNKNOWN_KID_SECONDS


def _verification_key(token: str, algorithm: str):
    if algorithm == "HS256":
        secret = config.supabase_jwt_secret()
        if not secret:
            raise _unauthorized("HS256 tokens cannot be verified: no JWT secret is configured")
        return secret
    if algorithm in ASYMMETRIC:
        client = jwks_client()
        if client is None:
            raise _unauthorized("tokens cannot be verified: no Supabase URL is configured")
        kid = jwt.get_unverified_header(token).get("kid")
        now = _now()
        if isinstance(kid, str) and _unknown_kids.get(kid, 0) > now:
            raise _unauthorized("no signing key for this token")
        try:
            return client.get_signing_key_from_jwt(token).key
        except jwt.PyJWKClientConnectionError as exc:
            log.warning("the JWKS endpoint is unreachable: %s", exc)
            raise HTTPException(status_code=503, detail="token verification is unavailable") from exc
        except jwt.PyJWTError as exc:
            log.info("no signing key for a token (kid %r): %s", kid, exc)
            if isinstance(kid, str):
                _remember_unknown(kid, now)
            raise _unauthorized("no signing key for this token") from exc
    raise _unauthorized(f"unsupported token algorithm {algorithm!r}")


def decode(token: str) -> User:
    """The user a valid access token names; HTTPException 401 otherwise."""
    try:
        algorithm = jwt.get_unverified_header(token).get("alg")
        key = _verification_key(token, algorithm)
        payload = jwt.decode(
            token, key, algorithms=[algorithm], audience=AUDIENCE, leeway=LEEWAY_SECONDS,
            options={"require": ["exp", "sub", "aud"]},
        )
        user_id = uuid.UUID(str(payload["sub"]))
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("the token has expired") from exc
    except (jwt.PyJWTError, ValueError) as exc:
        log.info("invalid token: %s", exc)
        raise _unauthorized("invalid token") from exc
    aal = payload.get("aal")
    return User(id=user_id, email=payload.get("email") or None,
                anonymous=bool(payload.get("is_anonymous", False)),
                aal=aal if isinstance(aal, str) else None)


def current_user(request: Request) -> User:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("missing bearer token")
    return decode(token.strip())
