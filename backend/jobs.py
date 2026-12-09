"""The expiry job: conversations past their expiry and sandboxes idle for seven days.

`expire(now)` runs through the owner connection (`db.admin_tx`), outside row-level security,
and returns how many conversations and sandboxes it removed.

* A conversation is removed when its `expires_at` is before `now`. The column is set when the
  conversation is saved: 24 hours ahead with retention `none`, 30 days ahead with `30d`, never
  with `forever` (backend/store.py). Its proposals go with it.
* A sandbox is an account whose preferences say `sandbox`, whose Supabase Auth user is
  anonymous and whose `last_used_at` is more than SANDBOX_IDLE before `now`. Its rows, its
  Redis keys and its Auth user are deleted in the order of `me.erase_account`. A sandbox whose
  Auth user has since been linked to an email is an account: it is kept and its `sandbox`
  flag is cleared.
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

log = logging.getLogger(__name__)
router = APIRouter(prefix="/api/jobs")


def _idle_sandboxes(conn: psycopg.Connection, now: datetime) -> list[uuid.UUID]:
    """Users to erase; accounts that left the sandbox state lose the flag instead."""
    conn.execute(
        "update preferences p set sandbox = false from auth.users u"
        " where u.id = p.user_id and p.sandbox and u.is_anonymous is not true"
    )
    rows = conn.execute(
        "select p.user_id from preferences p join auth.users u on u.id = p.user_id"
        " where p.sandbox and u.is_anonymous and p.last_used_at < %s order by p.last_used_at",
        (now - SANDBOX_IDLE,),
    ).fetchall()
    return [row[0] for row in rows]


def expire(now: datetime) -> dict[str, int]:
    """Remove the conversations and idle sandboxes that expired before `now`."""
    with db.admin_tx() as conn:
        conversations = conn.execute(
            "delete from conversations where expires_at < %s", (now,)
        ).rowcount
        sandboxes = _idle_sandboxes(conn, now)

    erased = 0
    for user_id in sandboxes:
        try:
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
