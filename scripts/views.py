"""Every view of the portfolio, by name.

The API, the static export and the settings compute endpoint build their bodies here, so
every surface serves the same names and the same numbers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from scripts import config, lenses, portfolio, settings
from scripts.lenses import LensConfig


@dataclass(frozen=True)
class Data:
    """What a view is computed from.

    `from_files` says the data comes from the environment's files, which include the snapshot
    log and contributions CSV the benchmark view reads. Data built from entries alone (a
    stored book) has neither, so its benchmark is derived from the entries.
    """

    entries: list
    options: dict
    plan: dict
    buckets: dict
    cfg: LensConfig
    from_files: bool = False


def load() -> Data:
    """The data the environment selects."""
    return Data(*portfolio.load_data(), lenses.load(), from_files=True)


def _allocation(d: Data) -> dict:
    return portfolio.compute_allocation(d.entries, d.options, d.plan, d.buckets, d.cfg)


def _goals(d: Data) -> dict:
    return portfolio.compute_goals(d.entries, d.options, d.plan, d.cfg)


def _holdings(d: Data) -> dict:
    return portfolio.compute_holdings(d.entries, d.options, d.plan, d.buckets, d.cfg)


def _drift(d: Data) -> list:
    return portfolio.compute_drift(_allocation(d), d.plan, d.cfg)


def _snapshot(d: Data) -> dict:
    allocation = _allocation(d)
    return {
        "summary": portfolio.compute_summary(d.entries, d.options, portfolio.planning_lens(d.plan, d.cfg)),
        "lens_totals": portfolio.compute_lens_totals(d.entries, d.options, portfolio.enabled_lenses(d.plan, d.cfg)),
        "allocation": allocation,
        "drift": portfolio.compute_drift(allocation, d.plan, d.cfg),
        "holdings": _holdings(d),
        "goals": _goals(d),
    }


def _benchmark(d: Data) -> list:
    if d.from_files:
        return portfolio.compute_benchmark(d.entries, d.plan, d.cfg)
    return portfolio.compute_book_benchmark(d.entries, d.options, d.plan, d.cfg)


def _settings(d: Data) -> dict:
    return {
        "settings": settings.current_document(d.plan, d.buckets, d.cfg),
        "choices": settings.choices(d.entries, d.cfg),
        "writable": config.config_writable(),
    }


VIEWS: dict[str, Callable[[Data], object]] = {
    "snapshot": _snapshot,
    "holdings": _holdings,
    "holdings/treemap": lambda d: portfolio.compute_treemap(d.entries, d.options, d.plan, d.cfg),
    "holdings/history": lambda d: portfolio.compute_holdings_history(d.entries, d.options, d.plan, d.cfg),
    "allocation": _allocation,
    "drift": _drift,
    "goals": _goals,
    "targets": lambda d: portfolio.compute_targets_progress(_allocation(d), d.plan, _goals(d)),
    "display": lambda d: portfolio.compute_display(d.buckets, d.plan, d.cfg),
    "benchmark": _benchmark,
    "settings": _settings,
}

# Views read from files of their own, whatever the plan and the ledger say.
STANDALONE: dict[str, Callable[[], object]] = {
    "history": lambda: portfolio.read_snapshot_log(),
}

NAMES = (*VIEWS, *STANDALONE)


def route(name: str):
    """The body of one view over the data the environment selects."""
    if name in STANDALONE:
        return STANDALONE[name]()
    return VIEWS[name](load())
