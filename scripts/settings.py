"""The settings document: what a person can change about a plan without touching the ledger.

A document is a JSON object with the sections

    lenses             ids of the currency lenses the views show
    planning_lens      lens the plan is measured in
    benchmark          id of the benchmark the performance views compare with
    savings_per_month  monthly savings, in the planning lens
    goals              [{id, name, amount, accounts, note?}] in funding order
    rules              [{id, kind, bucket, ...kind fields, label?, note?}]
    targets            {bucket: {phase, ...phase fields, note?}}
    buckets            {id: {label, type, color, accounts}}

The document is the editable part of plan.yaml and buckets.yaml. Plan `notes` and bucket
`display` are not editable and survive every change. Lenses and benchmarks are chosen from
the ones lenses.yaml declares; accounts are chosen from the ledger's asset accounts.
A benchmark with a rate history is quoted in the configuration's planning lens, so it is
accepted only while that lens plans.

`validate_document` is the only gate: it rejects unknown keys at every level, enforces the
limits below and checks every reference, collecting one message per offender. A document
it returns is safe to apply, write or compute with.
"""

from __future__ import annotations

import copy
import dataclasses
import math
import os
import re
import tempfile
from pathlib import Path

import yaml
from beancount.core import data as bean

from scripts import config
from scripts.lenses import LensConfig

MAX_GOALS = 20
MAX_RULES = 30
MAX_BUCKETS = 30
MAX_TARGETS = 30
MAX_ACCOUNTS = 100
MAX_STRING = 200
MAX_AMOUNT = 1e12

ID = re.compile(r"[a-z0-9_]{1,40}")
COLOR = re.compile(r"#[0-9a-fA-F]{6}")

TOP_KEYS = ("lenses", "planning_lens", "benchmark", "savings_per_month", "goals", "rules", "targets", "buckets")
GOAL_KEYS = {"id", "name", "amount", "accounts", "note"}
RULE_COMMON = {"id", "kind", "bucket", "label", "note"}
RULE_FIELDS = {
    "max_pct": {"cap_pct"},
    "pct_range": {"target_pct_low", "target_pct_high"},
    "amount_band": {"floor", "cap", "suspended"},
}
TARGET_PHASES = ("grow", "reduce", "monitor", "operational")
TARGET_KEYS = {"phase", "after_goal", "start_pct", "target_pct_low", "target_pct_high", "cap_pct", "rule", "note"}
TARGET_PERCENTS = ("start_pct", "target_pct_low", "target_pct_high", "cap_pct")
BUCKET_KEYS = {"label", "type", "color", "accounts"}


class SettingsError(ValueError):
    """A document was rejected; `errors` holds one message per offender."""

    def __init__(self, errors: list[str]):
        super().__init__("; ".join(errors))
        self.errors = list(errors)


# ─── Reading the current state ────────────────────────────────────────────────


def current_document(plan: dict, buckets: dict, cfg: LensConfig) -> dict:
    """The document that describes `plan` and `buckets`, with defaults filled from `cfg`."""
    from scripts import portfolio

    document = {
        "lenses": list(plan.get("lenses") or cfg.ids),
        "planning_lens": portfolio.planning_lens(plan, cfg),
        "benchmark": portfolio.selected_benchmark(plan, cfg).id,
        "savings_per_month": plan.get("savings_per_month") or 0,
        "goals": copy.deepcopy(plan.get("goals") or []),
        "rules": copy.deepcopy(plan.get("rules") or []),
        "targets": copy.deepcopy(plan.get("targets") or {}),
        "buckets": {
            name: {key: copy.deepcopy(value) for key, value in definition.items() if key in BUCKET_KEYS}
            for name, definition in portfolio.bucket_defs(buckets).items()
        },
    }
    return document


def choices(entries: list, cfg: LensConfig) -> dict:
    """What a document may reference: declared lenses and benchmarks, and the ledger's
    asset accounts."""
    accounts = sorted({e.account for e in entries if isinstance(e, bean.Open) and e.account.startswith("Assets:")})
    return {
        "lenses": [{"id": l.id, "label": l.label, "symbol": l.symbol, "kind": l.kind} for l in cfg.lenses],
        "benchmarks": [{"id": b.id, "kind": b.kind, "label": b.label} for b in cfg.benchmarks],
        "accounts": accounts,
    }


# ─── Validation ───────────────────────────────────────────────────────────────


def _is_number(value) -> bool:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:  # an integer too large for a float
        return False


def _member(value, allowed) -> bool:
    """Whether `value` is one of `allowed`; only strings are, so a list or object is never hashed."""
    return isinstance(value, str) and value in allowed


class _Checker:
    """Collects messages while normalizing one document."""

    def __init__(self, cfg: LensConfig, accounts):
        self.cfg = cfg
        self.accounts = None if accounts is None else set(accounts)
        self.errors: list[str] = []

    def fail(self, message: str) -> None:
        self.errors.append(message)

    def unknown_keys(self, where: str, item: dict, allowed) -> None:
        for key in item:
            if key not in allowed:
                self.fail(f"{where}: unknown key {str(key)[:MAX_STRING]!r}")

    def text(self, where: str, item: dict, key: str, required: bool = False):
        value = item.get(key)
        if value is None:
            if required:
                self.fail(f"{where}: {key} is required")
            return None
        if not isinstance(value, str) or len(value) > MAX_STRING:
            self.fail(f"{where}: {key} must be a string of at most {MAX_STRING} characters")
            return None
        return value

    def number(self, where: str, item: dict, key: str, low: float, high: float, positive: bool = False):
        value = item.get(key)
        if not _is_number(value) or value > high or (value <= low if positive else value < low):
            bound = f"greater than {low:g}" if positive else f"at least {low:g}"
            self.fail(f"{where}: {key} must be a finite number {bound} and at most {high:g}")
            return None
        return value

    def identifier(self, kind: str, index: int, value) -> str | None:
        """The label of an entry and whether its id is usable."""
        if isinstance(value, str) and ID.fullmatch(value):
            return value
        shown = value if isinstance(value, str) else f"#{index + 1}"
        self.fail(f"{kind} {str(shown)[:MAX_STRING]!r}: id must match [a-z0-9_]{{1,40}}")
        return None

    def account_list(self, where: str, value) -> list[str]:
        if value is None:
            return []
        if not isinstance(value, list):
            self.fail(f"{where}: accounts must be a list")
            return []
        if len(value) > MAX_ACCOUNTS:
            self.fail(f"{where}: at most {MAX_ACCOUNTS} accounts (got {len(value)})")
            return []
        found = []
        for account in value:
            if not isinstance(account, str) or len(account) > MAX_STRING:
                self.fail(f"{where}: an account must be a string of at most {MAX_STRING} characters")
            elif self.accounts is not None and account not in self.accounts:
                self.fail(f"{where}: unknown account {account}")
            else:
                found.append(account)
        return found

    def collection(self, name: str, value, limit: int, kind) -> bool:
        if not isinstance(value, kind):
            self.fail(f"{name} must be a {'list' if kind is list else 'object'}")
            return False
        if len(value) > limit:
            self.fail(f"{name}: at most {limit} entries (got {len(value)})")
            return False
        return True


def _optional(result: dict, key: str, value) -> None:
    if value is not None:
        result[key] = value


def _goals(check: _Checker, raw) -> list[dict]:
    if not check.collection("goals", raw, MAX_GOALS, list):
        return []
    goals, seen, owner = [], set(), {}
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            check.fail(f"goal #{index + 1} must be an object")
            continue
        goal_id = check.identifier("goal", index, item.get("id"))
        where = f"goal {goal_id!r}" if goal_id else f"goal #{index + 1}"
        check.unknown_keys(where, item, GOAL_KEYS)
        if goal_id in seen:
            check.fail(f"{where}: duplicate id")
        seen.add(goal_id)
        amount = check.number(where, item, "amount", 0, MAX_AMOUNT, positive=True)
        name = check.text(where, item, "name", required=True)
        note = check.text(where, item, "note")
        accounts = check.account_list(where, item.get("accounts"))
        for account in accounts:
            if account in owner:
                check.fail(f"{where}: account {account} already counts towards goal {owner[account]!r}")
            owner[account] = goal_id
        if goal_id and amount is not None and name is not None:
            goal = {"id": goal_id, "name": name, "amount": amount, "accounts": accounts}
            _optional(goal, "note", note)
            goals.append(goal)
    return goals


def _buckets(check: _Checker, raw) -> dict:
    if not check.collection("buckets", raw, MAX_BUCKETS, dict):
        return {}
    buckets, owner = {}, {}
    for index, (bucket_id, item) in enumerate(raw.items()):
        name = check.identifier("bucket", index, bucket_id)
        where = f"bucket {name!r}" if name else f"bucket #{index + 1}"
        if not isinstance(item, dict):
            check.fail(f"{where} must be an object")
            continue
        check.unknown_keys(where, item, BUCKET_KEYS)
        label = check.text(where, item, "label", required=True)
        kind = check.text(where, item, "type")
        color = item.get("color")
        if color is not None and not (isinstance(color, str) and COLOR.fullmatch(color)):
            check.fail(f"{where}: color must look like #rrggbb")
            color = None
        accounts = check.account_list(where, item.get("accounts"))
        for account in accounts:
            if account in owner:
                check.fail(f"{where}: account {account} is already in bucket {owner[account]!r}")
            owner[account] = name
        if name and label is not None:
            bucket = {"label": label}
            _optional(bucket, "type", kind)
            _optional(bucket, "color", color)
            bucket["accounts"] = accounts
            buckets[name] = bucket
    return buckets


def _rules(check: _Checker, raw, bucket_ids: set) -> list[dict]:
    if not check.collection("rules", raw, MAX_RULES, list):
        return []
    rules, seen = [], set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            check.fail(f"rule #{index + 1} must be an object")
            continue
        rule_id = check.identifier("rule", index, item.get("id"))
        where = f"rule {rule_id!r}" if rule_id else f"rule #{index + 1}"
        kind = item.get("kind")
        if not _member(kind, RULE_FIELDS):
            check.fail(f"{where}: kind must be one of {', '.join(RULE_FIELDS)}")
            continue
        check.unknown_keys(where, item, RULE_COMMON | RULE_FIELDS[kind])
        if rule_id in seen:
            check.fail(f"{where}: duplicate id")
        seen.add(rule_id)
        bucket = item.get("bucket")
        if not _member(bucket, bucket_ids):
            check.fail(f"{where}: bucket {str(bucket)[:MAX_STRING]!r} is not defined")
        rule = {"id": rule_id, "kind": kind, "bucket": bucket}
        _optional(rule, "label", check.text(where, item, "label"))
        _optional(rule, "note", check.text(where, item, "note"))
        if kind == "max_pct":
            rule["cap_pct"] = check.number(where, item, "cap_pct", 0, 100)
        elif kind == "pct_range":
            low = check.number(where, item, "target_pct_low", 0, 100)
            high = check.number(where, item, "target_pct_high", 0, 100)
            if low is not None and high is not None and low > high:
                check.fail(f"{where}: target_pct_low must not exceed target_pct_high")
            rule["target_pct_low"], rule["target_pct_high"] = low, high
        else:
            floor = check.number(where, item, "floor", 0, MAX_AMOUNT)
            cap = check.number(where, item, "cap", 0, MAX_AMOUNT)
            if floor is not None and cap is not None and floor > cap:
                check.fail(f"{where}: floor must not exceed cap")
            rule["floor"], rule["cap"] = floor, cap
            suspended = item.get("suspended", False)
            if not isinstance(suspended, bool):
                check.fail(f"{where}: suspended must be true or false")
            rule["suspended"] = suspended
        if rule_id and _member(bucket, bucket_ids):
            rules.append(rule)
    return rules


def _targets(check: _Checker, raw, bucket_ids: set, goal_ids: set, rule_ids: set) -> dict:
    if not check.collection("targets", raw, MAX_TARGETS, dict):
        return {}
    targets = {}
    for bucket, item in raw.items():
        where = f"target {str(bucket)[:MAX_STRING]!r}"
        if bucket not in bucket_ids:
            check.fail(f"{where}: bucket is not defined")
            continue
        if not isinstance(item, dict):
            check.fail(f"{where} must be an object")
            continue
        check.unknown_keys(where, item, TARGET_KEYS)
        target = {}
        phase = item.get("phase")
        if not _member(phase, TARGET_PHASES):
            check.fail(f"{where}: phase must be one of {', '.join(TARGET_PHASES)}")
        target["phase"] = phase
        for key in TARGET_PERCENTS:
            if key in item:
                target[key] = check.number(where, item, key, 0, 100)
        low, high = target.get("target_pct_low"), target.get("target_pct_high")
        if low is not None and high is not None and low > high:
            check.fail(f"{where}: target_pct_low must not exceed target_pct_high")
        for key, known in (("after_goal", goal_ids), ("rule", rule_ids)):
            if item.get(key) is not None:
                if not _member(item[key], known):
                    check.fail(f"{where}: {key} {str(item[key])[:MAX_STRING]!r} is not defined")
                target[key] = item[key]
        _optional(target, "note", check.text(where, item, "note"))
        targets[bucket] = target
    return targets


def validate_document(doc, cfg: LensConfig, accounts) -> dict:
    """A normalized copy of `doc`, or SettingsError naming every offender.

    `accounts` are the accounts a goal or bucket may hold (see `choices`). None skips the
    check that an account exists, for callers that validate the shape before they have
    loaded a ledger; the document is then fully checked only once it is validated again
    with the ledger's accounts.
    """
    if not isinstance(doc, dict):
        raise SettingsError(["the document must be an object"])
    check = _Checker(cfg, accounts)
    for key in doc:
        if key not in TOP_KEYS:
            check.fail(f"unknown key {str(key)[:MAX_STRING]!r}")

    result: dict = {}
    if "lenses" in doc:
        lenses = doc["lenses"]
        if not isinstance(lenses, list) or not lenses or len(lenses) > len(cfg.ids):
            check.fail("lenses must be a non-empty list of declared lens ids")
        else:
            bad = [l for l in lenses if not _member(l, cfg.ids)]
            for lens in bad:
                check.fail(f"lenses: unknown lens {str(lens)[:MAX_STRING]!r}")
            if len(set(map(str, lenses))) != len(lenses):
                check.fail("lenses: a lens is listed twice")
            elif not bad:
                result["lenses"] = list(lenses)
    if "planning_lens" in doc:
        if _member(doc["planning_lens"], cfg.ids):
            result["planning_lens"] = doc["planning_lens"]
        else:
            check.fail(f"planning_lens: unknown lens {str(doc['planning_lens'])[:MAX_STRING]!r}")
    if "benchmark" in doc:
        if _member(doc["benchmark"], {b.id for b in cfg.benchmarks}):
            result["benchmark"] = doc["benchmark"]
        else:
            check.fail(f"benchmark: unknown benchmark {str(doc['benchmark'])[:MAX_STRING]!r}")
    chosen = next((b for b in cfg.benchmarks if b.id == result.get("benchmark")), None)
    if chosen is not None and chosen.column and "planning_lens" in result and result["planning_lens"] != cfg.planning:
        check.fail(f"benchmark: {chosen.id!r} holds a rate history quoted in {cfg.planning}, "
                   f"so it cannot be compared in the planning lens {result['planning_lens']}")
    savings = check.number("document", {"savings_per_month": doc.get("savings_per_month", 0)},
                           "savings_per_month", 0, MAX_AMOUNT)
    result["savings_per_month"] = savings if savings is not None else 0

    goals = _goals(check, doc.get("goals", []))
    buckets = _buckets(check, doc.get("buckets", {}))
    rules = _rules(check, doc.get("rules", []), set(buckets))
    targets = _targets(check, doc.get("targets", {}), set(buckets), {g["id"] for g in goals},
                       {r["id"] for r in rules})
    if check.errors:
        raise SettingsError(check.errors)
    result.update(goals=goals, rules=rules, targets=targets, buckets=buckets)
    return {key: result[key] for key in TOP_KEYS if key in result}


# ─── Applying and writing ─────────────────────────────────────────────────────


def apply_document(doc: dict, plan: dict, buckets: dict) -> tuple[dict, dict]:
    """New (plan, buckets) carrying a validated document; the arguments are not modified.

    Plan `notes` and bucket `display` are not part of the document and are kept.
    """
    new_plan = {key: copy.deepcopy(value) for key, value in plan.items() if key not in TOP_KEYS}
    document = copy.deepcopy(doc)
    for key in TOP_KEYS:
        if key != "buckets" and key in document:
            new_plan[key] = document[key]
    new_buckets = {key: copy.deepcopy(value) for key, value in buckets.items() if key != "buckets"}
    new_buckets["buckets"] = document.get("buckets", {})
    return new_plan, new_buckets


def _write_atomically(path: Path, text: str) -> None:
    """Write `text` to `path` through a temporary file in the same directory."""
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def write_document(doc: dict, plan: dict, buckets: dict) -> None:
    """Save a validated document to PLAN_FILE and BUCKETS_FILE, each replaced atomically."""
    new_plan, new_buckets = apply_document(doc, plan, buckets)
    dump = lambda data: yaml.safe_dump(data, sort_keys=False, allow_unicode=True)  # noqa: E731
    _write_atomically(config.buckets_file(), dump(new_buckets))
    _write_atomically(config.plan_file(), dump(new_plan))


# ─── Computing ────────────────────────────────────────────────────────────────


def compute_views(data, doc) -> dict[str, object]:
    """Every view of `data` computed with the settings `doc`, keyed by view name.

    Nothing is stored: the document is validated against what `data` declares, applied to
    copies of its plan and buckets, and the views are built from the result. Views that
    read files of their own (`views.STANDALONE`) are not included.
    """
    from scripts import views

    document = validate_document(doc, data.cfg, choices(data.entries, data.cfg)["accounts"])
    plan, buckets = apply_document(document, data.plan, data.buckets)
    applied = dataclasses.replace(data, plan=plan, buckets=buckets)
    return {name: build(applied) for name, build in views.VIEWS.items()}
