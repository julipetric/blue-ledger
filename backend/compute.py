"""Routes that take a settings document: compute views with it, or save it.

`POST /api/compute` is public. It accepts only a settings document, bounds its size, takes
no paths or URLs, reads only the data the environment selects (the bundled demo unless the
install points elsewhere) and stores nothing. `PUT /api/settings` writes the YAML files and
is available only on installs that set CONFIG_WRITABLE=1. `GET /api/config` publishes the
values the browser needs to reach the authentication service.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request
from starlette.concurrency import run_in_threadpool

from scripts import config, settings, views

MAX_BODY_BYTES = 64 * 1024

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
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/api/compute")
async def compute(request: Request):
    document = await _read_document(request)

    def run():
        return settings.compute_views(_load(), document)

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
        "auth": bool(url and key and config.database_url()),
    }
