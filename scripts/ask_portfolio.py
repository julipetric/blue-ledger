#!/usr/bin/env python3
"""Read-only portfolio answers for the agent, as JSON.

Each topic loads the ledger once and calls the same engine functions as the API, so the
agent quotes exactly the numbers the dashboard shows. Answers only re-key engine output;
they never compute a figure of their own. Amounts are in the plan's lens, named in each
answer. Nothing here writes a file.

Usage:
    uv run python scripts/ask_portfolio.py <topic>

Topics:
    allocation  value and share of each bucket
    drift       every plan rule and its state
    goals       savings goals: current, amount, gap and estimated months
    assess      allocation, drift and goals together (for the advisor)
"""

from __future__ import annotations

import json
import sys

from scripts import portfolio, views


def answer_allocation() -> dict:
    allocation = views.route("allocation")
    return {
        "topic": "allocation",
        "description": f"Value and share of each bucket in {allocation['_meta']['lens']} (% of net portfolio)",
        "buckets": {
            name: {"label": val.get("label", name), "value": val["value"], "pct": round(val["pct"], 2)}
            for name, val in allocation.items() if name != "_meta"
        },
        "_meta": allocation["_meta"],
    }


def answer_drift() -> dict:
    return {
        "topic": "drift",
        "description": "Plan rules: max_pct caps alert, pct_range targets are soft, amount_band bands warn or alert",
        "rules": views.route("drift"),
    }


def answer_goals() -> dict:
    goals = views.route("goals")
    return {
        "topic": "goals",
        "description": f"Savings goals in {goals['lens']}, funded in order",
        **goals,
        "note": "Months are estimates from the monthly savings rate, not dates.",
    }


def answer_assess() -> dict:
    data = views.load()
    allocation = portfolio.compute_allocation(data.entries, data.options, data.plan, data.buckets, data.cfg)
    return {
        "topic": "assess",
        "description": f"Allocation, drift and savings goals in {allocation['_meta']['lens']}",
        "allocation": {k: v for k, v in allocation.items() if k != "_meta"},
        "allocation_meta": allocation["_meta"],
        "drift_rules": portfolio.compute_drift(allocation, data.plan, data.cfg),
        "goals": portfolio.compute_goals(data.entries, data.options, data.plan, data.cfg),
    }


TOPICS = {
    "allocation": answer_allocation,
    "drift": answer_drift,
    "goals": answer_goals,
    "assess": answer_assess,
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv or argv[0] not in TOPICS:
        print(f"Usage: uv run python scripts/ask_portfolio.py <{' | '.join(TOPICS)}>", file=sys.stderr)
        return 1
    try:
        result = TOPICS[argv[0]]()
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
