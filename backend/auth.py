"""Bearer-token authentication for the signed-in API.

`current_user` is a FastAPI dependency that turns `Authorization: Bearer <jwt>` into a
`User`, or answers 401. The tokens are Supabase Auth access tokens:

* An asymmetric token (RS256 or ES256) is verified against the project's JWKS at
  `{SUPABASE_URL}/auth/v1/.well-known/jwks.json`. The `PyJWKClient` is created once per
  process and caches the keys it fetches.
* An HS256 token is verified with `SUPABASE_JWT_SECRET`; without a configured secret it is
  rejected.

Only those algorithms are accepted, so an unsigned token, or an HS256 token signed with a
public key, never verifies. The audience must be `authenticated` and the token must carry
`exp` and a `sub` that is a UUID.

`_jwks_client` is the process-wide JWKS client; tests assign an object with a
`get_signing_key_from_jwt(token)` method to it.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass

import jwt
from fastapi import HTTPException, Request

from scripts import config

AUDIENCE = "authenticated"
ASYMMETRIC = ("RS256", "ES256")
LEEWAY_SECONDS = 10

_jwks_client = None


@dataclass(frozen=True)
class User:
    id: uuid.UUID
    email: str | None
    anonymous: bool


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
        _jwks_client = jwt.PyJWKClient(url, cache_keys=True)
    return _jwks_client


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(status_code=401, detail=detail, headers={"WWW-Authenticate": "Bearer"})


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
        try:
            return client.get_signing_key_from_jwt(token).key
        except jwt.PyJWTError as exc:
            raise _unauthorized(f"no signing key for this token: {exc}") from exc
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
        raise _unauthorized(f"invalid token: {exc}") from exc
    return User(id=user_id, email=payload.get("email") or None,
                anonymous=bool(payload.get("is_anonymous", False)))


def current_user(request: Request) -> User:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized("missing bearer token")
    return decode(token.strip())
