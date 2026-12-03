#!/usr/bin/env python3
"""Shared computation engine.

Loads the beancount ledger in-process, maps asset accounts into plan buckets
(buckets.yaml), and computes allocation, drift against the plan's rules, holdings by broker
and type, ladder progress, milestone estimates and portfolio totals.

The API, the static export, the agent tools and the CLI all call these functions, so every
surface shows the same number for the same question. This module only reads the ledger;
journal writes go through scripts/record.py.

Valuation uses the planning lens USDMEP unless a function says otherwise, at the date given
by ``config.valuation_date()``.

Usage:
    uv run python scripts/portfolio.py
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import yaml
from beancount import loader
from beancount.core import convert, data as bdata, prices
from beancount.core.inventory import Inventory
from beanquery import query

from scripts import config

# beanquery parses each query with a PEG parser that nests close to 1000 Python frames;
# called a few frames below a top-level script it exceeds the default recursion limit.
sys.setrecursionlimit(max(sys.getrecursionlimit(), 3000))

# Lens commodities: the four currencies every holding is valued in.
LENSES = ["ARS", "ARS_REAL", "USDMEP", "USDCCL"]
PLANNING_LENS = "USDMEP"

# Currencies and lens units. They are money, not instruments, so position views skip them.
MONEY_COMMODITIES = {"ARS", "USD", "USDMEP", "USDCCL", "USDBLUE", "ARS_REAL"}


# ─── Helpers ──────────────────────────────────────────────────────────────────


def today() -> str:
    return config.valuation_date()


def inv_value(inv: Inventory):
    """Return the number of a converted inventory, or None when it is empty.

    After CONVERT the inventory holds one position in the target currency. When a
    commodity has no price path to the target it stays in its own currency as a second
    position; the first position is still the converted amount.
    """
    positions = list(inv)
    if not positions:
        return None
    return positions[0].units.number


def broker_of(account: str) -> str:
    """Third segment of an asset account: Assets:Broker:<Broker>:... → <Broker>."""
    parts = account.split(":")
    return parts[2] if len(parts) >= 3 else "Other"


def is_cash(account: str) -> bool:
    return "Cash" in account.split(":")


# ─── Data loading ─────────────────────────────────────────────────────────────


def _read_yaml(path: Path, name: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            content = yaml.safe_load(f)
    except FileNotFoundError as e:
        raise RuntimeError(f"config file missing: {e}") from e
    if content is None:
        raise RuntimeError(f"{name} is empty: {path}")
    return content


def load_ledger(ledger_file: Path | None = None):
    """Load the ledger and return (entries, options). Loader errors raise RuntimeError."""
    path = ledger_file or config.ledger_file()
    entries, errors, options = loader.load_file(str(path))
    if errors:
        raise RuntimeError(
            f"Ledger has {len(errors)} error(s); fix them with bean-check first:\n"
            + "\n".join(str(e) for e in errors)
        )
    return entries, options


def load_data():
    """Load ledger, plan and buckets: (entries, options, plan, buckets).

    Every recoverable failure (loader errors, a missing or empty config file) raises
    RuntimeError, so callers catch a single exception type.
    """
    entries, options = load_ledger()
    plan = _read_yaml(config.plan_file(), "plan")
    buckets = _read_yaml(config.buckets_file(), "buckets")
    if "buckets" not in buckets:
        raise RuntimeError(f"buckets file has no 'buckets' section: {config.buckets_file()}")
    return entries, options, plan, buckets


def bucket_defs(buckets: dict) -> dict:
    return buckets.get("buckets", {})


def account_to_bucket(buckets: dict) -> dict[str, str]:
    mapping = {}
    for name, definition in bucket_defs(buckets).items():
        for account in definition.get("accounts", []):
            mapping[account] = name
    return mapping


def bucket_label(buckets: dict, name: str) -> str:
    return bucket_defs(buckets).get(name, {}).get("label", name)


# ─── Account value queries ────────────────────────────────────────────────────


def query_account_values(entries, options, lens: str = PLANNING_LENS, as_of: str | None = None) -> dict:
    """Return {account: Decimal | None}: each asset account converted to `lens`."""
    sql = (
        f"SELECT account, CONVERT(SUM(position), '{lens}', {as_of or today()}) AS val "
        f"WHERE account ~ '^Assets' GROUP BY account ORDER BY account"
    )
    _, rows = query.run_query(entries, options, sql)
    return {row[0]: inv_value(row[1]) for row in rows}


def query_liabilities(entries, options, lens: str = PLANNING_LENS, as_of: str | None = None) -> Decimal:
    """Total of Liabilities accounts in `lens` (negative when something is owed)."""
    sql = (
        f"SELECT CONVERT(SUM(position), '{lens}', {as_of or today()}) AS val "
        f"WHERE account ~ '^Liabilities'"
    )
    _, rows = query.run_query(entries, options, sql)
    if not rows:
        return Decimal(0)
    value = inv_value(rows[0][0])
    return value if value is not None else Decimal(0)


# ─── Holdings ─────────────────────────────────────────────────────────────────


def compute_holdings(entries, options, buckets: dict) -> dict:
    """Group asset values (USDMEP) by broker and by bucket type.

    Returns {"by_broker": {broker: {usd, accounts}}, "by_type": {type: {usd, accounts}}}.
    Every type declared in buckets.yaml appears, with zero when nothing holds it; accounts
    in no bucket fall under "unmapped".
    """
    acct_vals = query_account_values(entries, options)
    account_to_type = {}
    for definition in bucket_defs(buckets).values():
        for account in definition.get("accounts", []):
            account_to_type[account] = definition.get("type", "unknown")

    by_broker: dict = {}
    by_type: dict = {}
    for account, val in acct_vals.items():
        if val is None or val == 0:
            continue
        usd = float(val)
        broker = by_broker.setdefault(broker_of(account), {"usd": 0.0, "accounts": []})
        broker["usd"] += usd
        broker["accounts"].append(account)
        btype = by_type.setdefault(account_to_type.get(account, "unmapped"), {"usd": 0.0, "accounts": []})
        btype["usd"] += usd
        btype["accounts"].append(account)

    for definition in bucket_defs(buckets).values():
        by_type.setdefault(definition.get("type", "unknown"), {"usd": 0.0, "accounts": []})

    return {"by_broker": by_broker, "by_type": by_type}


def compute_treemap(entries, options) -> list:
    """Broker → account hierarchy of investment assets for the treemap chart.

    Cash accounts (any segment equal to "Cash") are left out. Each child carries its
    USDMEP and ARS value, units and commodity. Brokers are sorted by USDMEP value,
    largest first; brokers with no investment asset are omitted.
    """
    acct_usd = query_account_values(entries, options, lens="USDMEP")
    acct_ars = query_account_values(entries, options, lens="ARS")

    _, pos_rows = query.run_query(
        entries, options, "SELECT account, SUM(position) WHERE account ~ '^Assets' GROUP BY account"
    )
    acct_units: dict[str, float] = {}
    acct_commodity: dict[str, str] = {}
    for account, inv in pos_rows:
        for pos in inv:
            acct_units[account] = acct_units.get(account, 0.0) + float(pos.units.number)
            acct_commodity[account] = pos.units.currency

    brokers: dict[str, dict] = {}
    for account, usd_val in acct_usd.items():
        if usd_val is None or float(usd_val) <= 0 or is_cash(account):
            continue
        name = broker_of(account)
        ars_val = acct_ars.get(account)
        usd = round(float(usd_val), 2)
        ars = round(float(ars_val), 2) if ars_val is not None else None
        node = brokers.setdefault(name, {"name": name, "value_usdmep": 0.0, "value_ars": 0.0, "children": []})
        node["value_usdmep"] = round(node["value_usdmep"] + usd, 2)
        if ars is not None:
            node["value_ars"] = round(node["value_ars"] + ars, 2)
        node["children"].append({
            "name": account.split(":")[-1],
            "account": account,
            "commodity": acct_commodity.get(account),
            "units": round(acct_units[account], 6) if account in acct_units else None,
            "value_usdmep": usd,
            "value_ars": ars,
        })
    return sorted(brokers.values(), key=lambda b: b["value_usdmep"], reverse=True)


def compute_holdings_history(entries, options) -> dict:
    """Units, ARS value and USDMEP value per instrument on every price date.

    The ledger is walked once, accumulating one inventory per asset account, and each
    date is valued with beancount's price map. Money commodities are skipped: the chart
    shows instruments.

    Returns {"dates": [...], "series": {commodity: {"units": [...], "ars": [...], "usdmep": [...]}}},
    with None where the instrument was not held on that date.
    """
    as_of = date.fromisoformat(today())
    price_dates = sorted({e.date for e in entries if isinstance(e, bdata.Price) and e.date <= as_of})
    if not price_dates:
        return {"dates": [], "series": {}}

    price_map = prices.build_price_map(entries)
    transactions = sorted((e for e in entries if isinstance(e, bdata.Transaction)), key=lambda e: e.date)
    balances: dict[str, Inventory] = defaultdict(Inventory)
    next_txn = 0

    snapshots = []
    for target_date in price_dates:
        while next_txn < len(transactions) and transactions[next_txn].date <= target_date:
            for posting in transactions[next_txn].postings:
                if posting.account.startswith("Assets"):
                    balances[posting.account].add_position(posting)
            next_txn += 1

        units_snap: dict[str, float] = {}
        ars_snap: dict[str, float] = {}
        usd_snap: dict[str, float] = {}
        for inventory in balances.values():
            commodity = None
            for pos in inventory:
                if pos.units.currency in MONEY_COMMODITIES:
                    continue
                commodity = pos.units.currency
                units_snap[commodity] = units_snap.get(commodity, 0.0) + float(pos.units.number)
            if commodity is None:
                continue
            for lens, snap in (("ARS", ars_snap), ("USDMEP", usd_snap)):
                val = inv_value(inventory.reduce(convert.convert_position, lens, price_map, target_date))
                if val is not None:
                    snap[commodity] = snap.get(commodity, 0.0) + float(val)
        snapshots.append({"units": units_snap, "ars": ars_snap, "usdmep": usd_snap})

    commodities = sorted({c for snap in snapshots for c, units in snap["units"].items() if units})
    series = {
        comm: {
            "units": [round(s["units"][comm], 6) if s["units"].get(comm) else None for s in snapshots],
            "ars": [round(s["ars"][comm], 2) if s["units"].get(comm) and comm in s["ars"] else None for s in snapshots],
            "usdmep": [round(s["usdmep"][comm], 2) if s["units"].get(comm) and comm in s["usdmep"] else None for s in snapshots],
        }
        for comm in commodities
    }
    return {"dates": [d.isoformat() for d in price_dates], "series": series}


# ─── Allocation ───────────────────────────────────────────────────────────────


def compute_allocation(entries, options, plan: dict, buckets: dict) -> dict:
    """Map asset values to plan buckets and return each bucket's USDMEP value and share.

    The denominator is net equity: gross assets plus Liabilities (which are negative).
    Leverage held inside an instrument, such as a parity unit that already nets its own
    debt, needs no Liabilities account and so does not separate gross from net.
    Accounts in no bucket fall under "unmapped".

    Returns {bucket: {"usd", "pct", "label"}, ..., "_meta": {net_total_usd,
    gross_total_usd, leverage_usd, valuation_date}}.
    """
    acct_vals = query_account_values(entries, options)
    mapping = account_to_bucket(buckets)

    bucket_totals: dict[str, Decimal] = {}
    gross_total = Decimal(0)
    for account, val in acct_vals.items():
        if val is None:
            continue
        gross_total += val
        name = mapping.get(account, "unmapped")
        bucket_totals[name] = bucket_totals.get(name, Decimal(0)) + val

    leverage = query_liabilities(entries, options)
    net_total = gross_total + leverage

    result: dict = {}
    for name, total in bucket_totals.items():
        pct = float(total / net_total * 100) if net_total > 0 else 0.0
        result[name] = {"usd": float(total), "pct": pct, "label": bucket_label(buckets, name)}
    result["_meta"] = {
        "net_total_usd": float(net_total),
        "gross_total_usd": float(gross_total),
        "leverage_usd": float(-leverage),
        "valuation_date": today(),
    }
    return result


# ─── Drift rules ──────────────────────────────────────────────────────────────
#
# plan.yaml `rules` is a list. Each rule names a bucket and a kind:
#
#   max_pct    hard cap on the bucket's share. state: "alert" above cap_pct, else "ok".
#   pct_range  soft target range. state: "soft" outside [target_pct_low, target_pct_high],
#              else "ok". A soft rule never raises an alert: it is direction, not a limit.
#   usd_band   floor and cap in USD for a bucket valued in absolute terms (a cushion).
#              state: "warn" below floor_usd, "alert" above cap_usd, else "ok".
#              `suspended: true` turns the band off; the state is then "ok".


def _rule_bucket_alloc(allocation: dict, rule: dict) -> dict:
    return allocation.get(rule.get("bucket", ""), {})


def _label(rule: dict, allocation: dict) -> str:
    name = rule.get("label") or _rule_bucket_alloc(allocation, rule).get("label") or rule.get("bucket", rule["id"])
    return name


def evaluate_rule(rule: dict, allocation: dict) -> dict:
    kind = rule.get("kind")
    alloc = _rule_bucket_alloc(allocation, rule)
    name = _label(rule, allocation)
    base = {"rule": rule["id"], "kind": kind, "bucket": rule.get("bucket")}

    if kind == "max_pct":
        pct = alloc.get("pct", 0.0)
        cap = rule["cap_pct"]
        return {
            **base,
            "actual_pct": pct,
            "threshold_pct": cap,
            "drift_pct": round(pct - cap, 2),
            "state": "alert" if pct > cap else "ok",
            "label": f"{name}: {pct:.1f}% (cap {cap}%)",
        }

    if kind == "pct_range":
        pct = alloc.get("pct", 0.0)
        low, high = rule["target_pct_low"], rule["target_pct_high"]
        if pct > high:
            drift = pct - high
        elif pct < low:
            drift = pct - low
        else:
            drift = 0.0
        return {
            **base,
            "actual_pct": pct,
            "target_low": low,
            "target_high": high,
            "drift_pct": round(drift, 2),
            "state": "ok" if drift == 0 else "soft",
            "label": f"{name}: {pct:.1f}% (target {low}-{high}%)",
        }

    if kind == "usd_band":
        usd = alloc.get("usd", 0.0)
        floor, cap = rule["floor_usd"], rule["cap_usd"]
        suspended = bool(rule.get("suspended", False))
        if suspended:
            state = "ok"
        elif usd > cap:
            state = "alert"
        elif usd < floor:
            state = "warn"
        else:
            state = "ok"
        label = (
            f"{name}: US${usd:,.0f} (band suspended)"
            if suspended
            else f"{name}: US${usd:,.0f} (band US${floor:,.0f}-US${cap:,.0f})"
        )
        return {
            **base,
            "actual_usd": usd,
            "floor_usd": floor,
            "cap_usd": cap,
            "suspended": suspended,
            "state": state,
            "label": label,
        }

    raise RuntimeError(f"plan rule {rule.get('id')!r} has unknown kind {kind!r}")


def compute_drift(allocation: dict, plan: dict) -> list:
    """Evaluate every plan rule against the allocation, in plan order."""
    return [evaluate_rule(rule, allocation) for rule in plan.get("rules", [])]


def _cushion_rule(plan: dict) -> dict | None:
    """The usd_band rule that guards the cushion: plan.cushion_rule, or the first usd_band."""
    rules = plan.get("rules", [])
    wanted = plan.get("cushion_rule")
    for rule in rules:
        if rule.get("kind") == "usd_band" and (wanted is None or rule["id"] == wanted):
            return rule
    return None


def compute_buffer_status(allocation: dict, plan: dict) -> dict:
    """Cushion status on the SHORT / OK / ALERT scale.

    SHORT: below the floor (underfunded). OK: within the band, or band suspended.
    ALERT: above the cap (overfunded). Uses the same allocation figure as the cushion's
    drift rule, so the two views never disagree.
    """
    rule = _cushion_rule(plan)
    if rule is None:
        return {"status": "OK", "actual_usd": 0.0, "floor_usd": None, "cap_usd": None,
                "suspended": False, "bucket": None, "label": "No cushion rule in the plan"}
    evaluated = evaluate_rule(rule, allocation)
    status = {"ok": "OK", "warn": "SHORT", "alert": "ALERT"}[evaluated["state"]]
    usd = evaluated["actual_usd"]
    name = _label(rule, allocation)
    if evaluated["suspended"]:
        label = f"{name}: US${usd:,.0f} (band suspended)"
    else:
        label = (
            f"{name}: US${usd:,.0f} - {status} "
            f"(OK: US${rule['floor_usd']:,.0f}-US${rule['cap_usd']:,.0f})"
        )
    return {
        "status": status,
        "actual_usd": round(usd, 2),
        "floor_usd": rule["floor_usd"],
        "cap_usd": rule["cap_usd"],
        "suspended": evaluated["suspended"],
        "bucket": rule.get("bucket"),
        "label": label,
    }


def _rule_suspended(plan: dict, rule_id: str | None) -> bool:
    for rule in plan.get("rules", []):
        if rule.get("id") == rule_id:
            return bool(rule.get("suspended", False))
    return False


# ─── Ladder and milestones ────────────────────────────────────────────────────
#
# plan.yaml `ladder` is a list of tiers, funded in order. A tier sums the USDMEP value of
# its accounts and has either `target_usd` (a level to reach) or `cap_usd` (a ceiling for
# an operational balance). A cap tier may name the usd_band rule that guards it; while that
# rule is suspended the cap is not a goal and the tier reports no gap.


def compute_ladder(entries, options, plan: dict) -> dict:
    """Return {tier_id: {name, current_usd, target_usd, gap_usd, pct_filled, kind, suspended}}."""
    acct_vals = query_account_values(entries, options)
    result = {}
    for tier in plan.get("ladder", []):
        current = sum(float(acct_vals.get(a) or 0) for a in tier.get("accounts", []))
        kind = "cap" if "cap_usd" in tier else "target"
        target = float(tier["cap_usd"] if kind == "cap" else tier["target_usd"])
        gap = max(0.0, target - current)
        pct = min(100.0, current / target * 100) if target > 0 else 0.0
        suspended = kind == "cap" and _rule_suspended(plan, tier.get("rule"))
        result[tier["id"]] = {
            "name": tier.get("name", tier["id"]),
            "kind": kind,
            "current_usd": round(current, 2),
            "target_usd": target,
            "gap_usd": 0.0 if suspended else round(gap, 2),
            "pct_filled": round(pct, 1),
            "suspended": suspended,
            "note": tier.get("note"),
        }
    return result


def compute_milestones(ladder: dict, plan: dict, monthly_savings_usd: float | None = None) -> dict:
    """Estimate when each milestone's tiers are fully funded.

    A milestone is reached when every tier it lists has no gap. The ETA divides the
    combined gap by the monthly savings rate (plan.savings_rate_usd_mo, or the override);
    it is an estimate, flagged as such, not a date.

    Returns {milestone_id: {name, tiers, gap_usd, eta_months, savings_rate_usd_mo, is_estimate, done}}.
    """
    rate = monthly_savings_usd if monthly_savings_usd is not None else float(plan.get("savings_rate_usd_mo", 0))
    result = {}
    for milestone in plan.get("milestones", []):
        gap = sum(ladder.get(t, {}).get("gap_usd", 0.0) for t in milestone.get("tiers", []))
        if gap <= 0:
            eta = 0.0
        elif rate <= 0:
            eta = None
        else:
            eta = round(gap / rate, 1)
        result[milestone["id"]] = {
            "name": milestone.get("name", milestone["id"]),
            "tiers": milestone.get("tiers", []),
            "gap_usd": round(gap, 2),
            "eta_months": eta,
            "savings_rate_usd_mo": rate,
            "is_estimate": True,
            "done": gap <= 0,
        }
    return result


# ─── Targets tracker ──────────────────────────────────────────────────────────
#
# plan.yaml `targets` maps a bucket to the phase it is in:
#
#   grow         no ceiling; the bucket is meant to grow. `after_milestone` names the
#                milestone that unlocks it, and the label says whether it is reached.
#   reduce       move the share down into [target_pct_low, target_pct_high]. Progress runs
#                from `start_pct` (where the reduction began) to target_pct_high.
#   monitor      only a cap matters (cap_pct); no minimum.
#   operational  sized in USD, not as a share; the tracker shows its USD value.

PHASE_LABELS = {
    "grow": "grow",
    "reduce": "reduce",
    "monitor": "monitor · cap",
    "operational": "operational · USD sized",
}
ARROW_GOOD = "#27ae60"
ARROW_NEUTRAL = "#aaa"


def compute_targets_progress(allocation: dict, plan: dict, milestones: dict) -> list:
    """Per-bucket progress for the targets tracker, one entry per plan target, in plan order.

    Arrow, colour, label and progress are computed here so every surface renders the same
    thing without its own arithmetic.
    """
    results = []
    for bucket, cfg in plan.get("targets", {}).items():
        phase = cfg.get("phase", "")
        alloc = allocation.get(bucket, {})
        current_pct = alloc.get("pct", 0.0)
        current_usd = alloc.get("usd", 0.0)
        low, high, cap = cfg.get("target_pct_low"), cfg.get("target_pct_high"), cfg.get("cap_pct")

        if phase == "grow":
            arrow, color = "up", ARROW_GOOD
        elif phase == "reduce" and low is not None and high is not None:
            if current_pct > high:
                arrow = "down"
            elif current_pct < low:
                arrow = "up"
            else:
                arrow = "check"
            color = ARROW_GOOD
        else:
            arrow, color = "none", ARROW_NEUTRAL

        if phase == "grow" and cfg.get("after_milestone"):
            ms = milestones.get(cfg["after_milestone"], {})
            state = "reached" if ms.get("done") else "pending"
            phase_label = f"grow · after {ms.get('name', cfg['after_milestone'])} ({state})"
        elif phase == "operational" and _rule_suspended(plan, cfg.get("rule")):
            phase_label = "operational · band suspended"
        elif phase == "monitor" and cap is not None:
            phase_label = f"monitor · cap {cap}%"
        else:
            phase_label = PHASE_LABELS.get(phase, phase)

        show_progress = phase == "reduce" and high is not None
        progress = None
        if show_progress:
            start = cfg.get("start_pct", high)
            distance_total = max(start - high, 0.001)
            distance_done = max(start - current_pct, 0)
            progress = round(min(100.0, distance_done / distance_total * 100), 1)

        results.append({
            "bucket": bucket,
            "display_name": alloc.get("label") or bucket,
            "current_pct": round(current_pct, 1),
            "target_low": low,
            "target_high": high,
            "cap_pct": cap,
            "current_usd": round(current_usd, 2) if phase == "operational" else None,
            "arrow": arrow,
            "arrow_color": color,
            "phase": phase,
            "phase_label": phase_label,
            "show_progress_bar": show_progress,
            "progress_toward_target": progress,
            "note": cfg.get("note"),
        })
    return results


# ─── Totals ───────────────────────────────────────────────────────────────────


def _sum_query(entries, options, expr: str, lens: str, as_of: str) -> float:
    sql = f"SELECT CONVERT(SUM({expr}), '{lens}', {as_of}) AS val WHERE account ~ '^Assets'"
    _, rows = query.run_query(entries, options, sql)
    if not rows:
        return 0.0
    val = inv_value(rows[0][0])
    return float(val) if val is not None else 0.0


def compute_summary(entries, options, as_of: str | None = None) -> dict:
    """Portfolio cost basis, market value and unrealized gain in USDMEP.

    Values convert at the prices of `as_of` (default: the valuation date). A caller that
    wants the portfolio of a past day passes only the entries up to that day.
    """
    valuation_date = as_of or today()
    current = _sum_query(entries, options, "VALUE(position)", "USDMEP", valuation_date)
    invested = _sum_query(entries, options, "COST(position)", "USDMEP", valuation_date)
    gain = current - invested
    return {
        "invested_usd": round(invested, 2),
        "current_usd": round(current, 2),
        "gain_usd": round(gain, 2),
        "gain_pct": round(gain / invested * 100, 2) if invested > 0 else 0.0,
        "valuation_date": valuation_date,
    }


def compute_totals(entries, options, as_of: str | None = None) -> dict:
    """The two totals the snapshot log records: USDMEP (via compute_summary) and ARS."""
    valuation_date = as_of or today()
    summary = compute_summary(entries, options, as_of=valuation_date)
    total_ars = _sum_query(entries, options, "VALUE(position)", "ARS", valuation_date)
    return {
        "total_usd_mep": summary["current_usd"],
        "total_ars": round(total_ars, 2),
        "valuation_date": valuation_date,
    }


def compute_lens_totals(entries, options, as_of: str | None = None) -> dict:
    """Total market value in each of the four lenses: {lens: float}."""
    valuation_date = as_of or today()
    return {
        lens: round(_sum_query(entries, options, "VALUE(position)", lens, valuation_date), 2)
        for lens in LENSES
    }


# ─── Snapshot history and the blue-dollar benchmark ──────────────────────────


def read_snapshot_log(log_path: Path | None = None) -> list[dict]:
    """Records of the JSONL snapshot log sorted by date; unparseable lines are skipped."""
    path = log_path or config.snapshot_log()
    records = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    records.sort(key=lambda r: r["date"])
    return records


def load_blue_rates(path: Path | None = None) -> dict[str, float]:
    """{date: blue sell rate} from the FX history CSV (columns: date, blue_sell)."""
    path = path or config.fx_history_csv()
    rates: dict[str, float] = {}
    if not path.exists():
        return rates
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                rates[row["date"].strip()] = float(row["blue_sell"])
            except (KeyError, ValueError, AttributeError):
                continue
    return rates


def blue_rate_on(date_iso: str, rates: dict[str, float], lookback_days: int = 3) -> float | None:
    """Blue rate of `date_iso`, or of the closest earlier day within `lookback_days`.

    No rate is published on weekends and holidays, so the lookback covers them.
    """
    target = date.fromisoformat(date_iso)
    for offset in range(lookback_days + 1):
        rate = rates.get((target - timedelta(days=offset)).isoformat())
        if rate:
            return rate
    return None


def read_contribution_events(path: Path | None = None) -> list[tuple[str, float]]:
    """(date, cumulative ARS contributed) rows of the contributions CSV, by date."""
    path = path or config.contributions_csv()
    rows = []
    if not path.exists():
        return rows
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                rows.append((date.fromisoformat(row["date"].strip()).isoformat(), float(row["cumulative_ars"])))
            except (KeyError, ValueError, AttributeError):
                continue
    rows.sort(key=lambda r: r[0])
    return rows


def compute_benchmark(
    log_path: Path | None = None,
    fx_history_path: Path | None = None,
    contributions_path: Path | None = None,
) -> list:
    """Compare the portfolio with keeping every contributed peso in informal (blue) dollars.

    Each change in cumulative ARS contributed is converted at the blue sell rate of its
    date and frozen there; withdrawals subtract the same way. The running benchmark is
    joined to the snapshot log, carrying the last value forward between contributions.
    Reads files only; no ledger load.

    Returns [{date, portfolio_usd, benchmark_usd, gap_usd}, ...] sorted by date.
    """
    records = read_snapshot_log(log_path)
    rates = load_blue_rates(fx_history_path)

    events: list[tuple[str, float]] = []
    running = 0.0
    previous = 0.0
    for event_date, cumulative in read_contribution_events(contributions_path):
        delta = cumulative - previous
        previous = cumulative
        rate = blue_rate_on(event_date, rates)
        if rate:
            running += delta / rate
        events.append((event_date, running))

    result = []
    last = 0.0
    idx = 0
    for record in records:
        while idx < len(events) and events[idx][0] <= record["date"]:
            last = events[idx][1]
            idx += 1
        portfolio_usd = record.get("total_usd_mep", 0.0)
        result.append({
            "date": record["date"],
            "portfolio_usd": round(portfolio_usd, 2),
            "benchmark_usd": round(last, 2),
            "gap_usd": round(portfolio_usd - last, 2),
        })
    return result


# ─── Display configuration ────────────────────────────────────────────────────


def load_pricing() -> dict:
    """PRICING_FILE as a dict; empty when the file is absent."""
    path = config.pricing_file()
    if not path.exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def compute_display(buckets: dict, plan: dict, pricing: dict | None = None) -> dict:
    """Labels and colours for the UI: buckets.yaml `display`, bucket labels, plan notes and,
    from pricing.yaml, the base date of the ARS_REAL lens (its amounts are pesos of that date)."""
    display = dict(buckets.get("display", {}) or {})
    display["buckets"] = {
        name: {"label": d.get("label", name), "type": d.get("type"), "color": d.get("color")}
        for name, d in bucket_defs(buckets).items()
    }
    display["notes"] = plan.get("notes", [])
    base = ((pricing or {}).get("real_lens") or {}).get("base_date")
    display["lenses"] = {"real_base_date": str(base) if base else None}
    return display


# ─── CLI ──────────────────────────────────────────────────────────────────────


def main() -> int:
    try:
        entries, options, plan, buckets = load_data()
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    allocation = compute_allocation(entries, options, plan, buckets)
    ladder = compute_ladder(entries, options, plan)
    output = {
        "summary": compute_summary(entries, options),
        "allocation": allocation,
        "drift": compute_drift(allocation, plan),
        "holdings": compute_holdings(entries, options, buckets),
        "ladder": ladder,
        "milestones": compute_milestones(ladder, plan),
    }
    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
