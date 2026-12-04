#!/usr/bin/env python3
"""Shared computation engine.

Loads the beancount ledger in-process, maps asset accounts into plan buckets
(buckets.yaml), and computes allocation, drift against the plan's rules, holdings by broker
and type, progress towards savings goals and portfolio totals.

The API, the static export, the agent tools and the CLI all call these functions, so every
surface shows the same number for the same question. This module only reads the ledger;
journal writes go through scripts/record.py.

Currencies come from the lens configuration (scripts/lenses.py). Amounts are in the
planning lens unless a function says otherwise, valued at ``config.valuation_date()``. A
holding with no price path to a lens is an error: a total never silently leaves it out.

Usage:
    uv run python scripts/portfolio.py
"""

from __future__ import annotations

import calendar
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

from scripts import bql, config, lenses
from scripts.lenses import Benchmark, LensConfig

# beanquery parses each query with a PEG parser that nests close to 1000 Python frames;
# called a few frames below a top-level script it exceeds the default recursion limit.
sys.setrecursionlimit(max(sys.getrecursionlimit(), 3000))

# ─── Helpers ──────────────────────────────────────────────────────────────────


def today() -> str:
    return config.valuation_date()


def converted(inv: Inventory, lens: str, context: str):
    """The number of an inventory converted to `lens`, or None when it is empty.

    beancount leaves a commodity with no price path to the target in its own currency, as
    a position of its own; that raises RuntimeError naming it.
    """
    positions = [p for p in inv if p.units.number != 0]
    if not positions:
        return None
    foreign = sorted({p.units.currency for p in positions if p.units.currency != lens})
    if foreign:
        raise RuntimeError(f"no price path to {lens} for {', '.join(foreign)} ({context})")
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

    Every recoverable failure (loader errors, a missing, empty or inconsistent config file)
    raises RuntimeError, so callers catch a single exception type.
    """
    entries, options = load_ledger()
    plan = _read_yaml(config.plan_file(), "plan")
    buckets = _read_yaml(config.buckets_file(), "buckets")
    if "buckets" not in buckets:
        raise RuntimeError(f"buckets file has no 'buckets' section: {config.buckets_file()}")
    validate_plan(plan)
    return entries, options, plan, buckets


def validate_plan(plan: dict) -> None:
    """Goals need an id and a positive amount, and no account counts towards two of them."""
    owner: dict[str, str] = {}
    for goal in plan.get("goals") or []:
        goal_id, amount = goal.get("id"), goal.get("amount")
        if not goal_id or not isinstance(amount, (int, float)) or amount <= 0:
            raise RuntimeError(f"plan goal {goal_id!r} needs an id and a positive amount")
        for account in goal.get("accounts", []):
            if account in owner:
                raise RuntimeError(f"account {account} counts towards two goals: {owner[account]} and {goal_id}")
            owner[account] = goal_id


# ─── Lens choices ─────────────────────────────────────────────────────────────


def planning_lens(plan: dict, cfg: LensConfig) -> str:
    """The lens the plan is measured in: plan.planning_lens, else the configuration's."""
    return cfg.lens(plan.get("planning_lens") or cfg.planning).id


def enabled_lenses(plan: dict, cfg: LensConfig) -> tuple[str, ...]:
    """The lenses the views show, planning lens first, then plan.lenses (default: all)."""
    first = planning_lens(plan, cfg)
    chosen = [cfg.lens(lens_id).id for lens_id in plan.get("lenses") or cfg.ids]
    return (first, *[lens_id for lens_id in chosen if lens_id != first])


def selected_benchmark(plan: dict, cfg: LensConfig) -> Benchmark:
    """The benchmark the plan names, else the first declared one."""
    wanted = plan.get("benchmark") or cfg.benchmarks[0].id
    for benchmark in cfg.benchmarks:
        if benchmark.id == wanted:
            return benchmark
    raise RuntimeError(f"unknown benchmark {wanted!r}")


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


def query_account_values(entries, options, lens: str, as_of: str | None = None) -> dict:
    """Return {account: Decimal | None}: each asset account converted to `lens`."""
    as_of = as_of or today()
    sql = (
        f"SELECT account, CONVERT(SUM(position), '{lens}', {as_of}) AS val "
        f"WHERE account ~ '^Assets' GROUP BY account ORDER BY account"
    )
    _, rows = bql.run_query(entries, options, sql)
    return {row[0]: converted(row[1], lens, f"{row[0]} on {as_of}") for row in rows}


def query_liabilities(entries, options, lens: str, as_of: str | None = None) -> Decimal:
    """Total of Liabilities accounts in `lens` (negative when something is owed)."""
    as_of = as_of or today()
    sql = f"SELECT CONVERT(SUM(position), '{lens}', {as_of}) AS val WHERE account ~ '^Liabilities'"
    _, rows = bql.run_query(entries, options, sql)
    if not rows:
        return Decimal(0)
    value = converted(rows[0][0], lens, f"liabilities on {as_of}")
    return value if value is not None else Decimal(0)


# ─── Holdings ─────────────────────────────────────────────────────────────────


def compute_holdings(entries, options, plan: dict, buckets: dict, cfg: LensConfig) -> dict:
    """Group asset values (planning lens) by broker and by bucket type.

    Returns {"by_broker": {broker: {value, accounts}}, "by_type": {type: {value, accounts}}}.
    Every type declared in buckets.yaml appears, with zero when nothing holds it; accounts
    in no bucket fall under "unmapped".
    """
    acct_vals = query_account_values(entries, options, planning_lens(plan, cfg))
    account_to_type = {}
    for definition in bucket_defs(buckets).values():
        for account in definition.get("accounts", []):
            account_to_type[account] = definition.get("type", "unknown")

    by_broker: dict = {}
    by_type: dict = {}
    for account, val in acct_vals.items():
        if val is None or val == 0:
            continue
        amount = float(val)
        for groups, key in ((by_broker, broker_of(account)), (by_type, account_to_type.get(account, "unmapped"))):
            group = groups.setdefault(key, {"value": 0.0, "accounts": []})
            group["value"] += amount
            group["accounts"].append(account)

    for definition in bucket_defs(buckets).values():
        by_type.setdefault(definition.get("type", "unknown"), {"value": 0.0, "accounts": []})

    return {"by_broker": by_broker, "by_type": by_type}


def compute_treemap(entries, options, plan: dict, cfg: LensConfig) -> list:
    """Broker → account hierarchy of investment assets for the treemap chart.

    Cash accounts (any segment equal to "Cash") are left out. Brokers and children carry
    their value in every enabled lens. Brokers are sorted by planning-lens value, largest
    first; brokers with no investment asset are omitted.
    """
    lens_ids = enabled_lenses(plan, cfg)
    planning = lens_ids[0]
    values = {lens: query_account_values(entries, options, lens) for lens in lens_ids}

    _, pos_rows = bql.run_query(
        entries, options, "SELECT account, SUM(position) WHERE account ~ '^Assets' GROUP BY account"
    )
    acct_units: dict[str, float] = {}
    acct_commodity: dict[str, str] = {}
    for account, inv in pos_rows:
        for pos in inv:
            acct_units[account] = acct_units.get(account, 0.0) + float(pos.units.number)
            acct_commodity[account] = pos.units.currency

    brokers: dict[str, dict] = {}
    for account, planning_value in values[planning].items():
        if planning_value is None or planning_value <= 0 or is_cash(account):
            continue
        name = broker_of(account)
        own = {lens: round(float(values[lens][account]), 2) for lens in lens_ids}
        node = brokers.setdefault(name, {"name": name, "values": dict.fromkeys(lens_ids, 0.0), "children": []})
        for lens in lens_ids:
            node["values"][lens] = round(node["values"][lens] + own[lens], 2)
        node["children"].append({
            "name": account.split(":")[-1],
            "account": account,
            "commodity": acct_commodity.get(account),
            "units": round(acct_units[account], 6) if account in acct_units else None,
            "values": own,
        })
    return sorted(brokers.values(), key=lambda b: b["values"][planning], reverse=True)


def compute_holdings_history(entries, options, plan: dict, cfg: LensConfig) -> dict:
    """Units and value in every enabled lens per instrument on every price date.

    The ledger is walked once, accumulating one inventory per asset account, and each
    date is valued with beancount's price map. Money commodities are skipped: the chart
    shows instruments.

    Returns {"dates": [...], "series": {commodity: {"units": [...], "values": {lens: [...]}}}},
    with None where the instrument was not held, or has no price path to the lens yet.
    """
    lens_ids = enabled_lenses(plan, cfg)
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
        values_snap: dict[str, dict[str, float]] = {lens: {} for lens in lens_ids}
        unpriced: set[tuple[str, str]] = set()
        for inventory in balances.values():
            commodity = None
            for pos in inventory:
                if pos.units.currency in cfg.money_commodities:
                    continue
                commodity = pos.units.currency
                units_snap[commodity] = units_snap.get(commodity, 0.0) + float(pos.units.number)
            if commodity is None:
                continue
            for lens in lens_ids:
                reduced = inventory.reduce(convert.convert_position, lens, price_map, target_date)
                try:
                    val = converted(reduced, lens, str(target_date))
                except RuntimeError:
                    unpriced.add((commodity, lens))
                    continue
                if val is not None:
                    values_snap[lens][commodity] = values_snap[lens].get(commodity, 0.0) + float(val)
        for commodity, lens in unpriced:
            values_snap[lens].pop(commodity, None)
        snapshots.append((units_snap, values_snap))

    commodities = sorted({c for units, _ in snapshots for c, n in units.items() if n})
    series = {
        comm: {
            "units": [round(units[comm], 6) if units.get(comm) else None for units, _ in snapshots],
            "values": {
                lens: [
                    round(values[lens][comm], 2) if units.get(comm) and comm in values[lens] else None
                    for units, values in snapshots
                ]
                for lens in lens_ids
            },
        }
        for comm in commodities
    }
    return {"dates": [d.isoformat() for d in price_dates], "series": series}


# ─── Allocation ───────────────────────────────────────────────────────────────


def compute_allocation(entries, options, plan: dict, buckets: dict, cfg: LensConfig) -> dict:
    """Map asset values to plan buckets and return each bucket's value and share.

    The denominator is net equity: gross assets plus Liabilities (which are negative).
    Leverage held inside an instrument, such as a parity unit that already nets its own
    debt, needs no Liabilities account and so does not separate gross from net.
    Accounts in no bucket fall under "unmapped".

    Returns {bucket: {"value", "pct", "label"}, ..., "_meta": {lens, net_total,
    gross_total, leverage, valuation_date}}.
    """
    lens = planning_lens(plan, cfg)
    acct_vals = query_account_values(entries, options, lens)
    mapping = account_to_bucket(buckets)

    bucket_totals: dict[str, Decimal] = {}
    gross_total = Decimal(0)
    for account, val in acct_vals.items():
        if val is None:
            continue
        gross_total += val
        name = mapping.get(account, "unmapped")
        bucket_totals[name] = bucket_totals.get(name, Decimal(0)) + val

    leverage = query_liabilities(entries, options, lens)
    net_total = gross_total + leverage

    result: dict = {}
    for name, total in bucket_totals.items():
        pct = float(total / net_total * 100) if net_total > 0 else 0.0
        result[name] = {"value": float(total), "pct": pct, "label": bucket_label(buckets, name)}
    result["_meta"] = {
        "lens": lens,
        "net_total": float(net_total),
        "gross_total": float(gross_total),
        "leverage": float(-leverage),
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
#   amount_band  floor and cap, in the planning lens, for a bucket sized in money (a cash
#              reserve). state: "warn" below floor, "alert" above cap, else "ok".
#              `suspended: true` turns the band off; the state is then "ok".


def _rule_bucket_alloc(allocation: dict, rule: dict) -> dict:
    return allocation.get(rule.get("bucket", ""), {})


def _label(rule: dict, allocation: dict) -> str:
    name = rule.get("label") or _rule_bucket_alloc(allocation, rule).get("label") or rule.get("bucket", rule["id"])
    return name


def evaluate_rule(rule: dict, allocation: dict, symbol: str = "") -> dict:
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

    if kind == "amount_band":
        value = alloc.get("value", 0.0)
        floor, cap = rule["floor"], rule["cap"]
        suspended = bool(rule.get("suspended", False))
        if suspended:
            state = "ok"
        elif value > cap:
            state = "alert"
        elif value < floor:
            state = "warn"
        else:
            state = "ok"
        band = "band suspended" if suspended else f"band {symbol}{floor:,.0f}-{symbol}{cap:,.0f}"
        return {
            **base,
            "actual": value,
            "floor": floor,
            "cap": cap,
            "suspended": suspended,
            "state": state,
            "label": f"{name}: {symbol}{value:,.0f} ({band})",
        }

    raise RuntimeError(f"plan rule {rule.get('id')!r} has unknown kind {kind!r}")


def compute_drift(allocation: dict, plan: dict, cfg: LensConfig | None = None) -> list:
    """Evaluate every plan rule against the allocation, in plan order."""
    lens = allocation.get("_meta", {}).get("lens")
    symbol = cfg.lens(lens).symbol if cfg and lens else ""
    return [evaluate_rule(rule, allocation, symbol) for rule in plan.get("rules") or []]


def _rule_suspended(plan: dict, rule_id: str | None) -> bool:
    for rule in plan.get("rules") or []:
        if rule.get("id") == rule_id:
            return bool(rule.get("suspended", False))
    return False


# ─── Savings goals ────────────────────────────────────────────────────────────
#
# plan.yaml `goals` is a list, funded in order. A goal counts the planning-lens value of its
# accounts towards `amount`. An open goal's estimate is the gaps of this and every earlier
# goal divided by `savings_per_month`: the time until it is funded if all savings go to the
# goals in order. It is an estimate, not a date.


def compute_goals(entries, options, plan: dict, cfg: LensConfig) -> dict:
    """Return {lens, savings_per_month, goals: [{id, name, amount, current, gap, pct_filled,
    done, eta_months, accounts, note}]}, in plan order."""
    lens = planning_lens(plan, cfg)
    acct_vals = query_account_values(entries, options, lens)
    savings = float(plan.get("savings_per_month") or 0)
    pending = 0.0
    goals = []
    for item in plan.get("goals") or []:
        current = sum(float(acct_vals.get(a) or 0) for a in item.get("accounts", []))
        amount = float(item["amount"])
        gap = max(0.0, amount - current)
        done = gap <= 0
        pending += gap
        goals.append({
            "id": item["id"],
            "name": item.get("name", item["id"]),
            "amount": amount,
            "current": round(current, 2),
            "gap": round(gap, 2),
            "pct_filled": round(min(100.0, current / amount * 100), 1),
            "done": done,
            "eta_months": round(pending / savings, 1) if not done and savings > 0 else None,
            "accounts": list(item.get("accounts", [])),
            "note": item.get("note"),
        })
    return {"lens": lens, "savings_per_month": savings, "goals": goals}


# ─── Targets tracker ──────────────────────────────────────────────────────────
#
# plan.yaml `targets` maps a bucket to the phase it is in:
#
#   grow         no ceiling; the bucket is meant to grow. `after_goal` names the savings goal
#                that unlocks it, and the label says whether it is reached.
#   reduce       move the share down into [target_pct_low, target_pct_high]. Progress runs
#                from `start_pct` (where the reduction began) to target_pct_high.
#   monitor      only a cap matters (cap_pct); no minimum.
#   operational  sized in money, not as a share; the tracker shows its value.

PHASE_LABELS = {
    "grow": "grow",
    "reduce": "reduce",
    "monitor": "monitor · cap",
    "operational": "operational · fixed amount",
}
ARROW_GOOD = "#27ae60"
ARROW_NEUTRAL = "#aaa"


def compute_targets_progress(allocation: dict, plan: dict, goals: dict) -> list:
    """Per-bucket progress for the targets tracker, one entry per plan target, in plan order.

    Arrow, colour, label and progress are computed here so every surface renders the same
    thing without its own arithmetic.
    """
    by_id = {g["id"]: g for g in goals.get("goals", [])}
    results = []
    for bucket, cfg in (plan.get("targets") or {}).items():
        phase = cfg.get("phase", "")
        alloc = allocation.get(bucket, {})
        current_pct = alloc.get("pct", 0.0)
        current_value = alloc.get("value", 0.0)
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

        if phase == "grow" and cfg.get("after_goal"):
            goal = by_id.get(cfg["after_goal"], {})
            state = "reached" if goal.get("done") else "pending"
            phase_label = f"grow · after {goal.get('name', cfg['after_goal'])} ({state})"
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
            "current_value": round(current_value, 2) if phase == "operational" else None,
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


def _total(entries, options, expr: str, lens: str, as_of: str) -> float:
    sql = f"SELECT CONVERT(SUM({expr}), '{lens}', {as_of}) AS val WHERE account ~ '^Assets'"
    _, rows = bql.run_query(entries, options, sql)
    if not rows:
        return 0.0
    val = converted(rows[0][0], lens, f"total on {as_of}")
    return float(val) if val is not None else 0.0


def compute_summary(entries, options, lens: str, as_of: str | None = None) -> dict:
    """Portfolio cost basis, market value and unrealized gain in `lens`.

    Values convert at the prices of `as_of` (default: the valuation date). A caller that
    wants the portfolio of a past day passes only the entries up to that day.
    """
    valuation_date = as_of or today()
    current = _total(entries, options, "VALUE(position)", lens, valuation_date)
    invested = _total(entries, options, "COST(position)", lens, valuation_date)
    gain = current - invested
    return {
        "lens": lens,
        "invested": round(invested, 2),
        "current": round(current, 2),
        "gain": round(gain, 2),
        "gain_pct": round(gain / invested * 100, 2) if invested > 0 else 0.0,
        "valuation_date": valuation_date,
    }


def compute_lens_totals(entries, options, lens_ids, as_of: str | None = None) -> dict:
    """Total market value in each of `lens_ids`: {lens: float}."""
    valuation_date = as_of or today()
    return {lens: round(_total(entries, options, "VALUE(position)", lens, valuation_date), 2) for lens in lens_ids}


def available_lens_totals(entries, options, lens_ids, as_of: str | None = None) -> dict:
    """compute_lens_totals() without the lenses that have no price path on that date."""
    totals = {}
    for lens in lens_ids:
        try:
            totals.update(compute_lens_totals(entries, options, (lens,), as_of))
        except RuntimeError:
            continue
    return totals


# ─── Snapshot history ─────────────────────────────────────────────────────────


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


# ─── Benchmarks ───────────────────────────────────────────────────────────────


def load_rate_history(column: str, path: Path | None = None) -> dict[str, float]:
    """{date: rate} of `column` in the rate history CSV; rows without a number are skipped."""
    path = path or config.fx_history_csv()
    rates: dict[str, float] = {}
    if not path.exists():
        return rates
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                rates[row["date"].strip()] = float(row[column])
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
    return rates


def rate_on(date_iso: str, rates: dict[str, float], lookback_days: int = 3) -> float | None:
    """Rate of `date_iso`, or of the closest earlier day within `lookback_days`.

    No rate is published on weekends and holidays, so the lookback covers them.
    """
    target = date.fromisoformat(date_iso)
    for offset in range(lookback_days + 1):
        rate = rates.get((target - timedelta(days=offset)).isoformat())
        if rate:
            return rate
    return None


def read_contribution_events(path: Path | None = None) -> list[tuple[str, float]]:
    """(date, cumulative base currency contributed) rows of the contributions CSV, by date."""
    path = path or config.contributions_csv()
    rows = []
    if not path.exists():
        return rows
    with path.open(newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            try:
                rows.append((date.fromisoformat(row["date"].strip()).isoformat(), float(row["cumulative"])))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
    rows.sort(key=lambda r: r[0])
    return rows


def _price_on(price_map, pair: tuple[str, str], day: date) -> float | None:
    """Units of pair[1] per unit of pair[0] on `day` (the latest price up to it), or None."""
    if pair[0] == pair[1]:
        return 1.0
    _, rate = prices.get_price(price_map, pair, day)
    return float(rate) if rate else None


def _index_factor(price_map, cfg: LensConfig, day: date) -> float:
    """Real-lens units per unit of base on `day`; the first known one for earlier days."""
    pair = (cfg.base, cfg.of_kind("real")[0].id)
    factor = _price_on(price_map, pair, day)
    if factor is not None:
        return factor
    try:
        return float(prices.get_all_prices(price_map, pair)[0][1])
    except (KeyError, IndexError) as e:
        raise RuntimeError(f"no price index: the ledger has no {pair[0]} price in {pair[1]}") from e


def compute_benchmark(
    entries,
    plan: dict,
    cfg: LensConfig,
    log_path: Path | None = None,
    history_path: Path | None = None,
    contributions_path: Path | None = None,
) -> list:
    """Compare the portfolio with what its contributions would be worth left uninvested.

    The plan's benchmark (see scripts/lenses.py) turns each change in cumulative
    contributions into a holding on its date; withdrawals subtract the same way. That
    holding is valued on every date of the snapshot log, carrying it forward between
    contributions. Both sides are in the planning lens; log records without it, or dates
    with no price from base to it, are left out.

    Returns [{date, portfolio, benchmark, gap}, ...] sorted by date.
    """
    return _benchmark_series(entries, plan, cfg, read_snapshot_log(log_path),
                             read_contribution_events(contributions_path), history_path)


def compute_book_benchmark(entries, options, plan: dict, cfg: LensConfig, history_path: Path | None = None) -> list:
    """compute_benchmark() for a book that keeps no snapshot log or contributions file.

    Both inputs come from the entries: the portfolio of each month end from the first
    contribution through the valuation date (and of the valuation date itself), valued in
    the planning lens at that day's prices, and the contributions, which are the postings
    to Income:Contributions converted to the base currency on their dates. Contributions
    dated after the valuation date do not exist yet. A book with no contribution has an
    empty series. A benchmark with a rate column reads FX_HISTORY_CSV like the file-based
    one, since a rate history is not part of a ledger.
    """
    from scripts import sync_contributions

    end = date.fromisoformat(today())
    to_base = sync_contributions.base_converter(cfg, entries, history_path)
    events, cumulative = [], 0.0
    for event_date, amount, currency in sync_contributions.contributions_in(entries):
        converted = to_base(event_date, amount, currency)
        if converted is None or event_date > end.isoformat():
            continue
        cumulative += converted
        events.append((event_date, cumulative))
    if not events:
        return []

    lens = planning_lens(plan, cfg)
    days, cursor = [], date.fromisoformat(events[0][0]).replace(day=1)
    while cursor <= end:
        month_end = cursor.replace(day=calendar.monthrange(cursor.year, cursor.month)[1])
        if month_end < end:
            days.append(month_end)
        cursor = month_end + timedelta(days=1)
    days.append(end)
    records = [{"date": day.isoformat(), "totals": totals}
               for day, totals in _lens_totals_by_day(entries, lens, days)]
    return _benchmark_series(entries, plan, cfg, records, events, history_path)


def _lens_totals_by_day(entries, lens: str, days: list[date]):
    """(day, {lens: total}) for each of the ascending `days`, as available_lens_totals()
    gives it for the entries up to that day, in one walk of the ledger.

    Each sample sums the market value of every asset position at that day's prices and
    converts the sum to `lens`, which is what CONVERT(SUM(VALUE(position))) computes. A day
    with a position that has no price path to `lens` gets no total.
    """
    price_map = prices.build_price_map(entries)
    transactions = sorted((e for e in entries if isinstance(e, bdata.Transaction)), key=lambda e: e.date)
    balances: dict[str, Inventory] = defaultdict(Inventory)
    next_txn = 0
    for day in days:
        while next_txn < len(transactions) and transactions[next_txn].date <= day:
            for posting in transactions[next_txn].postings:
                if posting.account.startswith("Assets"):
                    balances[posting.account].add_position(posting)
            next_txn += 1
        market = Inventory()
        for inventory in balances.values():
            for position in inventory:
                market.add_amount(convert.get_value(position, price_map, day))
        reduced = market.reduce(convert.convert_position, lens, price_map, day)
        try:
            value = converted(reduced, lens, f"total on {day}")
        except RuntimeError:
            yield day, {}
            continue
        yield day, {lens: round(float(value) if value is not None else 0.0, 2)}


def _benchmark_series(entries, plan: dict, cfg: LensConfig, records: list[dict],
                      contribution_events: list[tuple[str, float]], history_path: Path | None) -> list:
    """The series of compute_benchmark() for the given records and (date, cumulative) events."""
    if not records:
        return []
    lens = planning_lens(plan, cfg)
    benchmark = selected_benchmark(plan, cfg)
    price_map = prices.build_price_map(entries)
    history = load_rate_history(benchmark.column, history_path) if benchmark.column else None

    events: list[tuple[str, float]] = []
    held = 0.0
    previous = 0.0
    for event_date, cumulative in contribution_events:
        delta = cumulative - previous
        previous = cumulative
        if benchmark.kind == "inflation":
            held += delta * _index_factor(price_map, cfg, date.fromisoformat(event_date))
        elif history is not None:
            rate = rate_on(event_date, history)
            if rate:
                held += delta / rate
        else:
            held += delta
        events.append((event_date, held))

    result = []
    last = 0.0
    idx = 0
    for record in records:
        while idx < len(events) and events[idx][0] <= record["date"]:
            last = events[idx][1]
            idx += 1
        value = (record.get("totals") or {}).get(lens)
        if value is None:
            continue
        day = date.fromisoformat(record["date"])
        if history is not None:
            uninvested = last
        else:
            to_lens = _price_on(price_map, (cfg.base, lens), day)
            if to_lens is None:
                continue
            base_value = last / _index_factor(price_map, cfg, day) if benchmark.kind == "inflation" else last
            uninvested = base_value * to_lens
        result.append({
            "date": record["date"],
            "portfolio": round(value, 2),
            "benchmark": round(uninvested, 2),
            "gap": round(value - uninvested, 2),
        })
    return result


# ─── Display configuration ────────────────────────────────────────────────────


def compute_display(buckets: dict, plan: dict, cfg: LensConfig) -> dict:
    """What the UI needs to label a view: the enabled lenses (planning lens first), the
    selected benchmark, buckets.yaml `display`, bucket labels and plan notes."""
    display = dict(buckets.get("display", {}) or {})
    display["buckets"] = {
        name: {"label": d.get("label", name), "type": d.get("type"), "color": d.get("color")}
        for name, d in bucket_defs(buckets).items()
    }
    display["notes"] = plan.get("notes") or []
    display["planning"] = planning_lens(plan, cfg)
    display["lenses"] = [
        {"id": lens.id, "label": lens.label, "symbol": lens.symbol, "kind": lens.kind, "note": lens.note}
        for lens in map(cfg.lens, enabled_lenses(plan, cfg))
    ]
    benchmark = selected_benchmark(plan, cfg)
    display["benchmark"] = {"id": benchmark.id, "kind": benchmark.kind, "label": benchmark.label}
    return display


# ─── CLI ──────────────────────────────────────────────────────────────────────


def main() -> int:
    try:
        entries, options, plan, buckets = load_data()
        cfg = lenses.load()
        allocation = compute_allocation(entries, options, plan, buckets, cfg)
        output = {
            "summary": compute_summary(entries, options, planning_lens(plan, cfg)),
            "allocation": allocation,
            "drift": compute_drift(allocation, plan, cfg),
            "holdings": compute_holdings(entries, options, plan, buckets, cfg),
            "goals": compute_goals(entries, options, plan, cfg),
        }
    except RuntimeError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print(json.dumps(output, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
