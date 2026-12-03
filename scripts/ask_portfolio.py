#!/usr/bin/env python3
"""Read-only portfolio answers for the agent, as JSON.

Each topic loads the ledger once and calls the same engine functions as the API, so the
agent quotes exactly the numbers the dashboard shows. Answers only re-key engine output;
they never compute a figure of their own. Nothing here writes a file.

Usage:
    uv run python scripts/ask_portfolio.py <topic>

Topics:
    allocation  share of each bucket in USD MEP
    drift       every plan rule and its state
    ladder      emergency ladder tiers: current, target, gap
    milestones  milestone gaps and estimated months to reach them
    buffer      peso cushion status (SHORT / OK / ALERT)
    assess      allocation, drift, ladder and milestones together (for the advisor)
"""

from __future__ import annotations

import json
import sys

from scripts import portfolio


def answer_allocation() -> dict:
    entries, options, plan, buckets = portfolio.load_data()
    allocation = portfolio.compute_allocation(entries, options, plan, buckets)
    return {
        "topic": "allocation",
        "description": "Share of each bucket in USD MEP (% of net portfolio)",
        "buckets": {
            name: {"label": val.get("label", name), "usd": val["usd"], "pct": round(val["pct"], 2)}
            for name, val in allocation.items() if name != "_meta"
        },
        "_meta": allocation["_meta"],
    }


def answer_drift() -> dict:
    entries, options, plan, buckets = portfolio.load_data()
    allocation = portfolio.compute_allocation(entries, options, plan, buckets)
    return {
        "topic": "drift",
        "description": "Plan rules: max_pct caps alert, pct_range targets are soft, usd_band bands warn or alert",
        "rules": portfolio.compute_drift(allocation, plan),
    }


def answer_ladder() -> dict:
    entries, options, plan, _ = portfolio.load_data()
    return {
        "topic": "ladder",
        "description": "Emergency ladder tiers in USD MEP, funded in order",
        "tiers": portfolio.compute_ladder(entries, options, plan),
    }


def answer_milestones() -> dict:
    entries, options, plan, _ = portfolio.load_data()
    ladder = portfolio.compute_ladder(entries, options, plan)
    return {
        "topic": "milestones",
        "description": "Milestone gaps in USD MEP and estimated months at the plan's savings rate",
        "milestones": portfolio.compute_milestones(ladder, plan),
        "note": "ETAs are estimates from the monthly savings rate, not dates.",
    }


def answer_buffer() -> dict:
    entries, options, plan, buckets = portfolio.load_data()
    allocation = portfolio.compute_allocation(entries, options, plan, buckets)
    return {
        "topic": "buffer",
        "description": "Peso cushion against its USD band",
        **portfolio.compute_buffer_status(allocation, plan),
    }


def answer_assess() -> dict:
    entries, options, plan, buckets = portfolio.load_data()
    allocation = portfolio.compute_allocation(entries, options, plan, buckets)
    ladder = portfolio.compute_ladder(entries, options, plan)
    return {
        "topic": "assess",
        "description": "Allocation, drift, ladder and milestones in USD MEP",
        "allocation": {k: v for k, v in allocation.items() if k != "_meta"},
        "allocation_meta": allocation["_meta"],
        "drift_rules": portfolio.compute_drift(allocation, plan),
        "ladder": ladder,
        "milestones": portfolio.compute_milestones(ladder, plan),
    }


TOPICS = {
    "allocation": answer_allocation,
    "drift": answer_drift,
    "ladder": answer_ladder,
    "milestones": answer_milestones,
    "buffer": answer_buffer,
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
