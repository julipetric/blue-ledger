"""The expiry job: conversations past their expiry and sandboxes idle for seven days.

`expire(now)` runs through the owner connection (`db.admin_tx`), outside row-level security,
and returns how many conversations and sandboxes it removed.

* A conversation is removed when its `expires_at` is before `now`. The column is set when the
  conversation is saved: 24 hours ahead with retention `none`, 30 days ahead with `30d`, never
  with `forever` (backend/store.py). Its proposals go with it.
* A sandbox is an account whose preferences say `sandbox`, whose Supabase Auth user is
  anonymous and whose `last_used_at` is more than SANDBOX_IDLE before `now`. Its rows, its
  Redis keys and its Auth user are deleted in the order of `me.erase_account`. A sandbox whose
  Auth user has been linked to an email is an account: it is kept and its `sandbox` flag is
  cleared. The conditions are read again just before each erasure, so an account that
  converted or was used after the selection is skipped and not counted. At most
  MAX_SANDBOXES_PER_RUN sandboxes are selected per run, longest idle first; the rest wait
  for the next run.
* An anonymous Auth user older than SANDBOX_IDLE that has no `preferences` row is an
  abandoned sign-in: no account or sandbox ever came of it, and nothing else would remove it.
  It is erased the same way, counted with the sandboxes and taken from the same per-run cap,
  after the idle sandboxes; its conditions are read again just before the erasure.
* Each sandbox is erased on its own: one that fails is logged and left for the next run
  while the others proceed, and only completed erasures are counted. The `preferences` row
  of a sandbox stays until its Auth user is deleted, so an interrupted erasure is selected
  again.

`POST /api/jobs/expire` runs the job for the platform's scheduler, which authenticates with
`Authorization: Bearer $CRON_SECRET`. The secret is compared in constant time; the route
answers 503 while CRON_SECRET is not configured, 401 for any other credential, and 503 when
the database cannot be reached. The response body is the counts.
"""

from __future__ import annotations

import hmac
import logging
import uuid
from datetime import datetime, timedelta, timezone

import psycopg
from fastapi import APIRouter, Header, HTTPException
from starlette.concurrency import run_in_threadpool

from backend import db, me
from scripts import config

SANDBOX_IDLE = timedelta(days=7)
# Erasures per run; sandboxes beyond the cap are selected again by the next run.
MAX_SANDBOXES_PER_RUN = 200

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/jobs")


def _clear_converted_flags(conn: psycopg.Connection) -> None:
    """Clear `sandbox` on every account whose Auth user is no longer anonymous."""
    conn.execute(
        "update preferences p set sandbox = false from auth.users u"
        " where u.id = p.user_id and p.sandbox and u.is_anonymous is not true"
    )


def _idle_sandboxes(conn: psycopg.Connection, now: datetime) -> list[uuid.UUID]:
    """Up to MAX_SANDBOXES_PER_RUN sandboxes idle since before `now - SANDBOX_IDLE`, longest idle first."""
    rows = conn.execute(
        "select p.user_id from preferences p join auth.users u on u.id = p.user_id"
        " where p.sandbox and u.is_anonymous and p.last_used_at < %s order by p.last_used_at limit %s",
        (now - SANDBOX_IDLE, MAX_SANDBOXES_PER_RUN),
    ).fetchall()
    return [row[0] for row in rows]


def _still_idle_sandbox(user_id: uuid.UUID, now: datetime) -> bool:
    """Whether `user_id` is still an anonymous sandbox idle for SANDBOX_IDLE, read just before
    its erasure. An account that linked an email or was used since the candidates were selected
    is not one; a converted account also loses its `sandbox` flag."""
    with db.admin_tx() as conn:
        row = conn.execute(
            "select 1 from preferences p join auth.users u on u.id = p.user_id"
            " where p.user_id = %s and p.sandbox and u.is_anonymous and p.last_used_at < %s",
            (user_id, now - SANDBOX_IDLE),
        ).fetchone()
        if row is None:
            _clear_converted_flags(conn)
        return row is not None


def _abandoned_sign_ins(conn: psycopg.Connection, now: datetime, limit: int) -> list[uuid.UUID]:
    """Up to `limit` anonymous Auth users created before `now - SANDBOX_IDLE` with no preferences row, oldest first."""
    if limit <= 0:
        return []
    rows = conn.execute(
        "select u.id from auth.users u where u.is_anonymous and u.created_at < %s"
        " and not exists (select 1 from preferences p where p.user_id = u.id)"
        " order by u.created_at limit %s",
        (now - SANDBOX_IDLE, limit),
    ).fetchall()
    return [row[0] for row in rows]


def _still_abandoned(user_id: uuid.UUID, now: datetime) -> bool:
    """Whether `user_id` is still an anonymous Auth user older than SANDBOX_IDLE without preferences."""
    with db.admin_tx() as conn:
        return conn.execute(
            "select 1 from auth.users u where u.id = %s and u.is_anonymous and u.created_at < %s"
            " and not exists (select 1 from preferences p where p.user_id = u.id)",
            (user_id, now - SANDBOX_IDLE),
        ).fetchone() is not None


def expire(now: datetime) -> dict[str, int]:
    """Remove the conversations and idle sandboxes that expired before `now`."""
    with db.admin_tx() as conn:
        conversations = conn.execute(
            "delete from conversations where expires_at < %s", (now,)
        ).rowcount
        _clear_converted_flags(conn)
        sandboxes = _idle_sandboxes(conn, now)
        abandoned = _abandoned_sign_ins(conn, now, MAX_SANDBOXES_PER_RUN - len(sandboxes))

    erased = 0
    for user_id in sandboxes + abandoned:
        try:
            if user_id in abandoned:
                if not _still_abandoned(user_id, now):
                    continue
                me.erase_account(user_id)
            else:
                if not _still_idle_sandbox(user_id, now):
                    continue
                me.erase_account(user_id, keep_preferences=True)
        except Exception:
            log.error("the sandbox %s could not be erased", user_id, exc_info=True)
        else:
            erased += 1
    return {"conversations": conversations, "sandboxes": erased}


@router.post("/expire")
async def expire_route(authorization: str | None = Header(default=None)):
    secret = config.cron_secret()
    if not secret:
        raise HTTPException(status_code=503, detail="the job secret is not configured on this server")
    expected = f"Bearer {secret}"
    if authorization is None or not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="invalid credentials", headers={"WWW-Authenticate": "Bearer"})
    try:
        return await run_in_threadpool(expire, datetime.now(timezone.utc))
    except (db.Unavailable, psycopg.OperationalError) as exc:
        log.error("the expiry job cannot reach the database: %s", exc)
        raise HTTPException(status_code=503, detail=me.DATABASE_UNAVAILABLE) from exc
