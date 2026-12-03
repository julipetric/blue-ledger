"""FastAPI app serving the engine's JSON.

Every route calls scripts/portfolio.py in-process, so the API returns exactly what the CLI,
the static export and the agent compute. Routes are read-only; journal writes go through
the validation gate (scripts/record.py).

`ROUTES` maps each endpoint name to the function that builds its body. The static export
(scripts/export_static.py) writes one JSON file per entry, so the static build and the
live API serve the same names.

Bind uvicorn to 127.0.0.1 when serving real books: the API exposes the whole portfolio.
API routes are registered before the static mount, which is a catch-all for "/".
"""

from __future__ import annotations

import os
from typing import Callable

from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from scripts import portfolio

app = FastAPI(title="Blue Ledger API", version="0.1.0")


def _loaded(fn: Callable) -> Callable[[], object]:
    """Wrap fn(entries, options, plan, buckets) so it loads the data itself."""
    def run():
        return fn(*portfolio.load_data())
    return run


def _snapshot(entries, options, plan, buckets):
    allocation = portfolio.compute_allocation(entries, options, plan, buckets)
    return {
        "summary": portfolio.compute_summary(entries, options),
        "lens_totals": portfolio.compute_lens_totals(entries, options),
        "allocation": allocation,
        "drift": portfolio.compute_drift(allocation, plan),
        "holdings": portfolio.compute_holdings(entries, options, buckets),
        "ladder": portfolio.compute_ladder(entries, options, plan),
    }


def _drift(entries, options, plan, buckets):
    return portfolio.compute_drift(portfolio.compute_allocation(entries, options, plan, buckets), plan)


def _milestones(entries, options, plan, buckets):
    return portfolio.compute_milestones(portfolio.compute_ladder(entries, options, plan), plan)


def _buffer(entries, options, plan, buckets):
    return portfolio.compute_buffer_status(portfolio.compute_allocation(entries, options, plan, buckets), plan)


def _targets(entries, options, plan, buckets):
    allocation = portfolio.compute_allocation(entries, options, plan, buckets)
    milestones = portfolio.compute_milestones(portfolio.compute_ladder(entries, options, plan), plan)
    return portfolio.compute_targets_progress(allocation, plan, milestones)


ROUTES: dict[str, Callable[[], object]] = {
    "snapshot": _loaded(_snapshot),
    "holdings": _loaded(lambda e, o, p, b: portfolio.compute_holdings(e, o, b)),
    "holdings/treemap": _loaded(lambda e, o, p, b: portfolio.compute_treemap(e, o)),
    "holdings/history": _loaded(lambda e, o, p, b: portfolio.compute_holdings_history(e, o)),
    "allocation": _loaded(portfolio.compute_allocation),
    "drift": _loaded(_drift),
    "ladder": _loaded(lambda e, o, p, b: portfolio.compute_ladder(e, o, p)),
    "milestones": _loaded(_milestones),
    "buffer": _loaded(_buffer),
    "targets": _loaded(_targets),
    "display": _loaded(lambda e, o, p, b: portfolio.compute_display(b, p, portfolio.load_pricing())),
    "history": lambda: portfolio.read_snapshot_log(),
    "benchmark": lambda: portfolio.compute_benchmark(),
}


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
