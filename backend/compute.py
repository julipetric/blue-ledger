"""Routes that take a settings document: compute views with it, or save it.

`POST /api/compute` is public. It accepts only a settings document, bounds its size, takes
no paths or URLs, reads only the data the environment selects (the bundled demo unless the
install points elsewhere) and writes nothing to disk. A computation costs seconds of CPU, so
the route is limited to RATE_LIMIT requests per client address per minute (429 beyond), checks
the shape of the document before it reads any data, and keeps the views of each distinct
document in Redis for an hour. The data is fixed for a deployment, so the cache key carries
the engine identifier (`engine_id`); an install that can rewrite its own plan
(CONFIG_WRITABLE=1) does not cache. `PUT /api/settings` writes the YAML files and is
available only on installs that set CONFIG_WRITABLE=1. `GET /api/config` publishes the
values the browser needs to reach the authentication service and whether the assistant
(backend/assistant.py) is configured (`assistant`), with the labels of the data it sends to
the model (`assistant_categories`) and the version of the consent text (`consent_version`).
"""

from __future__ import annotations

import json
import logging
import os
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from starlette.concurrency import run_in_threadpool

from backend import chat_limits, kv
from backend.agent import categories
from scripts import config, lenses, settings, views

log = logging.getLogger(__name__)

MAX_BODY_BYTES = 64 * 1024
RATE_LIMIT = 20
ENGINE_VERSION = "1"
DATA_UNAVAILABLE = "the server's data could not be loaded"
MAX_MESSAGE = 300
# An absolute Windows or POSIX path, so an engine message never discloses where files live.
_PATH = re.compile(r"(?:[A-Za-z]:[\\/]|(?<![\w.])/)[^\s'\"]*")

router = APIRouter()


async def _read_document(request: Request):
    """The JSON document in the request body.

    Answers 413 when the body is larger than MAX_BODY_BYTES, judged by the declared length
    and again by the bytes actually received, and 422 when it is not JSON.
    """
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail=["the document is larger than 64 KiB"])
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            raise HTTPException(status_code=413, detail=["the document is larger than 64 KiB"])
    try:
        return json.loads(body)
    except (ValueError, RecursionError) as exc:
        raise HTTPException(status_code=422, detail=["the body is not valid JSON"]) from exc


def _rejected(error: settings.SettingsError) -> HTTPException:
    return HTTPException(status_code=422, detail=error.errors)


def _load() -> views.Data:
    try:
        return views.load()
    except RuntimeError as exc:
        log.error("data could not be loaded: %s", exc)
        raise HTTPException(status_code=500, detail=DATA_UNAVAILABLE) from exc


def engine_id() -> str:
    """What the demo's views depend on besides the document: the deployed commit, else
    ENGINE_VERSION."""
    return os.environ.get("VERCEL_GIT_COMMIT_SHA") or ENGINE_VERSION


def client_address(request: Request) -> str:
    """The first address of X-Forwarded-For (the client, as the platform's proxy saw it), else
    the peer of the connection."""
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return (forwarded or (request.client.host if request.client else "unknown"))[:64]


def public_message(exc: Exception) -> str:
    """The message of an engine error, without file paths and at most MAX_MESSAGE characters."""
    return _PATH.sub("<path>", str(exc))[:MAX_MESSAGE]


@router.post("/api/compute")
async def compute(request: Request):
    if await run_in_threadpool(kv.hit_rate_limit, f"compute:{client_address(request)}", RATE_LIMIT):
        raise HTTPException(status_code=429, detail=f"too many requests: limit is {RATE_LIMIT} per minute",
                            headers={"Retry-After": "60"})
    document = await _read_document(request)
    cacheable = not config.config_writable()

    def run():
        try:
            cfg = lenses.load()
        except RuntimeError as exc:
            log.error("lenses could not be loaded: %s", exc)
            raise HTTPException(status_code=500, detail=DATA_UNAVAILABLE) from exc
        shape = settings.validate_document(document, cfg, None)
        doc_hash = kv.settings_hash(shape)
        if cacheable:
            cached = kv.get_cached_views("demo", engine_id(), doc_hash)
            if cached is not None:
                return cached
        try:
            body = jsonable_encoder(settings.compute_views(_load(), document))
        except RuntimeError as exc:
            raise HTTPException(status_code=422, detail=[public_message(exc)]) from exc
        if cacheable:
            kv.put_cached_views("demo", engine_id(), doc_hash, body)
        return body

    try:
        return {"views": await run_in_threadpool(run)}
    except settings.SettingsError as error:
        raise _rejected(error) from error


@router.put("/api/settings")
async def save_settings(request: Request):
    if not config.config_writable():
        raise HTTPException(status_code=403, detail="settings are read-only on this server")
    document = await _read_document(request)

    def run():
        data = _load()
        normalized = settings.validate_document(document, data.cfg, settings.choices(data.entries, data.cfg)["accounts"])
        settings.write_document(normalized, data.plan, data.buckets)
        return views.route("settings")

    try:
        return await run_in_threadpool(run)
    except settings.SettingsError as error:
        raise _rejected(error) from error


@router.get("/api/config")
def public_config():
    url, key = config.supabase_url(), config.supabase_anon_key()
    return {
        "supabase_url": url,
        "supabase_anon_key": key,
        "auth": bool(url and key and config.api_database_url()),
        "assistant": bool(chat_limits.enabled() and config.api_database_url()),
        "assistant_categories": categories.consent_labels(),
        "consent_version": categories.CONSENT_VERSION,
    }
