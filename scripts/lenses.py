"""Currency lenses and benchmarks, as declared in lenses.yaml (LENSES_FILE).

A lens is a currency every holding is valued in. Its kind says where its value comes from:

    base   the currency exchange rates are quoted in; exactly one
    rate   one unit is worth a quoted amount of base, one quote per day
    real   base deflated by a price index: one unit is a unit of base of `base_date`;
           at most one

`planning` is the lens the price pipeline takes pegged currencies from, and the default
lens of the plan. A *peg* is a currency that is not itself a lens and is worth exactly one
unit of each lens it names (dollar cash against two dollar rates, for example).

Benchmarks answer "what if the contributions had not been invested?":

    inflation   contributions grown with the real lens's price index
    cash        contributions kept in cash: as base currency, or converted on their date
                at the rate in `column` of FX_HISTORY_CSV, each unit then counting as one
                unit of the planning lens. `currency` names a contribution currency that
                counts one for one in those units, and `history` the source
                scripts/seed_history.py downloads the column from.

Lens ids are beancount commodities and are placed into queries, so they are restricted to
the commodity syntax.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import yaml

from scripts import config

LENS_ID = re.compile(r"[A-Z][A-Z0-9_]{1,23}")
LENS_KINDS = ("base", "rate", "real")
BENCHMARK_KINDS = ("inflation", "cash")


@dataclass(frozen=True)
class Lens:
    id: str
    label: str
    symbol: str
    kind: str
    note: str = ""
    sources: tuple = ()
    base_date: str | None = None
    index_base: float | None = None


@dataclass(frozen=True)
class Benchmark:
    id: str
    kind: str
    label: str
    currency: str | None = None
    column: str | None = None
    history: dict | None = None


@dataclass(frozen=True)
class LensConfig:
    base: str
    planning: str
    timezone: str
    market_calendar: str
    lenses: tuple[Lens, ...]
    pegs: dict[str, tuple[str, ...]]
    extra_money: tuple[str, ...]
    benchmarks: tuple[Benchmark, ...]

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(lens.id for lens in self.lenses)

    @property
    def money_commodities(self) -> frozenset[str]:
        """Commodities that are money, not instruments: position views skip them."""
        return frozenset((self.base, *self.ids, *self.pegs, *self.extra_money))

    def lens(self, lens_id: str) -> Lens:
        for lens in self.lenses:
            if lens.id == lens_id:
                return lens
        raise RuntimeError(f"unknown lens {lens_id!r}; declared: {', '.join(self.ids)}")

    def of_kind(self, kind: str) -> tuple[Lens, ...]:
        return tuple(lens for lens in self.lenses if lens.kind == kind)


def _fail(message: str) -> None:
    raise RuntimeError(f"lenses configuration: {message}")


def _parse_lens(item: dict) -> Lens:
    lens_id = str(item.get("id", ""))
    if not LENS_ID.fullmatch(lens_id):
        _fail(f"lens id {lens_id!r} must match {LENS_ID.pattern}")
    kind = item.get("kind")
    if kind not in LENS_KINDS:
        _fail(f"lens {lens_id}: unknown kind {kind!r}")
    base_date, index_base = item.get("base_date"), item.get("index_base")
    if kind == "real":
        if base_date is None:
            _fail(f"real lens {lens_id} needs base_date")
        if not isinstance(index_base, (int, float)) or index_base <= 0:
            _fail(f"real lens {lens_id} needs a positive index_base")
    return Lens(
        id=lens_id,
        label=str(item.get("label", lens_id)),
        symbol=str(item.get("symbol", lens_id + " ")),
        kind=kind,
        note=str(item.get("note", "")),
        sources=tuple(item.get("sources", ()) or ()),
        base_date=str(base_date) if base_date is not None else None,
        index_base=float(index_base) if index_base is not None else None,
    )


def _parse_benchmark(item: dict) -> Benchmark:
    bench_id = str(item.get("id", ""))
    if not bench_id:
        _fail("every benchmark needs an id")
    if item.get("kind") not in BENCHMARK_KINDS:
        _fail(f"benchmark {bench_id}: unknown kind {item.get('kind')!r}")
    return Benchmark(
        id=bench_id,
        kind=item["kind"],
        label=str(item.get("label", bench_id)),
        currency=item.get("currency"),
        column=item.get("column"),
        history=item.get("history"),
    )


def parse(data: dict) -> LensConfig:
    """Build a LensConfig from the contents of lenses.yaml; RuntimeError when invalid."""
    if not isinstance(data, dict) or not data.get("lenses"):
        _fail("a `lenses` list is required")
    declared = tuple(_parse_lens(item) for item in data["lenses"])
    ids = [lens.id for lens in declared]
    if len(set(ids)) != len(ids):
        _fail("a lens id is declared twice")

    bases = [lens.id for lens in declared if lens.kind == "base"]
    base = data.get("base")
    if bases != [base]:
        _fail(f"base {base!r} must be the only lens of kind base (found {bases})")
    if sum(lens.kind == "real" for lens in declared) > 1:
        _fail("at most one real lens")

    planning = data.get("planning", base)
    if planning not in ids:
        _fail(f"planning lens {planning!r} is not declared")

    pegs: dict[str, tuple[str, ...]] = {}
    for currency, targets in (data.get("pegs") or {}).items():
        unknown = [t for t in targets or [] if t not in ids]
        if currency in ids or not targets or unknown:
            _fail(f"peg {currency}: it must name declared lenses and not be one itself")
        pegs[str(currency)] = tuple(targets)

    benchmarks = tuple(_parse_benchmark(item) for item in data.get("benchmarks") or [])
    if not benchmarks:
        _fail("at least one benchmark is required")
    if any(b.kind == "inflation" for b in benchmarks) and not any(l.kind == "real" for l in declared):
        _fail("an inflation benchmark needs a real lens")

    return LensConfig(
        base=base,
        planning=planning,
        timezone=str(data.get("timezone", "UTC")),
        market_calendar=str(data.get("market_calendar", "US")),
        lenses=declared,
        pegs=pegs,
        extra_money=tuple(data.get("extra_money") or ()),
        benchmarks=benchmarks,
    )


def load(path: Path | None = None) -> LensConfig:
    path = path or config.lenses_file()
    try:
        content = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as e:
        raise RuntimeError(f"config file missing: {e}") from e
    return parse(content)
