"""FastAPI app serving the engine's JSON.

Every route builds a view of scripts/views.py in-process, so the API returns exactly what
the CLI, the static export and the agent compute. Journal writes go through the validation
gate (scripts/record.py); no route writes a journal.

`ROUTES` maps each endpoint name to the function that builds its body. The static export
(scripts/export_static.py) writes one JSON file per entry, so the static build and the
live API serve the same names.

Bind uvicorn to 127.0.0.1 when serving real books: the API exposes the whole portfolio.
The signed-in routes (backend/me.py), the assistant routes (backend/assistant.py), the job
routes (backend/jobs.py) and the settings routes (backend/compute.py) are registered before
the generic GET routes, which share their paths. API routes are registered before the static mount, which is a catch-all for "/".
"""

from __future__ import annotations

import os
from functools import partial
from typing import Callable

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from backend.assistant import router as assistant_router
from backend.compute import router as compute_router
from backend.jobs import router as jobs_router
from backend.me import router as me_router
from scripts import views

app = FastAPI(title="Blue Ledger API", version="0.1.0")

app.include_router(me_router)
app.include_router(assistant_router)
app.include_router(jobs_router)
app.include_router(compute_router)

ROUTES: dict[str, Callable[[], object]] = {name: partial(views.route, name) for name in views.NAMES}


def _register(name: str, fn: Callable[[], object]) -> None:
    def endpoint():
        try:
            return fn()
        except RuntimeError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc
    endpoint.__name__ = "api_" + name.replace("/", "_")
    app.get(f"/api/{name}")(endpoint)


for _name, _fn in ROUTES.items():
    _register(_name, _fn)


BUILD_DIR = os.environ.get("FRONTEND_BUILD", "frontend/build")
if os.path.isdir(BUILD_DIR):
    app.mount("/", StaticFiles(directory=BUILD_DIR, html=True), name="frontend")
