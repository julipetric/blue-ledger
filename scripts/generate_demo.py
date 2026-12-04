#!/usr/bin/env python3
"""Generate the synthetic demo dataset in demo/.

Everything is fictional: three generic brokers (Alpha, Beta, Gamma), invented tickers and a
simulated market. The output depends only on the seed, so two runs with the same seed write
byte-identical files.

Market (simulated every calendar day, 2023-01-01 to 2026-11-30):
- A US consumer price index that starts at 300 and slows from a high annual rate to a
  moderate one.
- The euro and sterling, quoted in dollars, as mean-reverting noise around a slow trend.
- Instruments: WRLD (world equity fund, USD) and GOVB (government bond fund, USD), EURX
  (European equity fund, EUR) and EUCB (euro corporate bond, EUR) by seeded random walk;
  MMUSD and MMEUR (money-market funds whose NAV accrues); a dollar term deposit; and
  LEVUSD (parity unit of a leveraged managed account: 1 LEVUSD = 1 USD of net capital).

Price directives are written on the first day, every Friday and the last day; transactions
use the simulated price of their own day.

Activity covers the eight transaction types: buys, FIFO sells with automatic capital
gain, a transfer between brokers, fund subscriptions and redemptions, currency exchanges,
dividends and coupons, and yield accrual (deposit interest and parity units), funded by
monthly contributions in dollars and euros.

Outputs: demo/ledger/ (main, accounts, one journal per year), demo/prices/ (one file per
year), lenses.yaml, plan.yaml, buckets.yaml, pricing.yaml, check.yaml,
snapshots/portfolio_log.jsonl, contributions.csv.

Usage:
    uv run python scripts/generate_demo.py [--seed 42] [--out demo]
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

from scripts import config, lenses, pricebook

START = date.fromisoformat(config.DEMO_START)
END = date.fromisoformat(config.DEMO_END)
CPI_BASE = 300.0

# (date, monthly rate of the price index) knots; values in between are interpolated linearly.
INFLATION_KNOTS = [
    (date(2023, 1, 1), 0.0052), (date(2023, 7, 1), 0.0030), (date(2023, 12, 1), 0.0028),
    (date(2024, 6, 1), 0.0025), (date(2025, 6, 1), 0.0022), (date(2026, 11, 30), 0.0021),
]


def D(x, places: str = "0.01") -> Decimal:
    return Decimal(str(x)).quantize(Decimal(places), ROUND_HALF_UP)


def interp(knots, d: date) -> float:
    for (d0, v0), (d1, v1) in zip(knots, knots[1:]):
        if d0 <= d <= d1:
            t = (d - d0).days / max((d1 - d0).days, 1)
            return v0 + (v1 - v0) * t
    return knots[-1][1]


def is_weekday(d: date) -> bool:
    return d.weekday() < 5


def next_weekday(d: date) -> date:
    while not is_weekday(d):
        d += timedelta(days=1)
    return d


def last_weekday_of_month(year: int, month: int) -> date:
    d = (date(year + (month == 12), month % 12 + 1, 1)) - timedelta(days=1)
    while not is_weekday(d):
        d -= timedelta(days=1)
    return d


# ─── Market simulation ────────────────────────────────────────────────────────


@dataclass
class Day:
    eur: Decimal            # dollars per euro
    gbp: Decimal            # dollars per pound
    cpi: Decimal
    real_factor: Decimal    # dollars of the index base date per current dollar
    prices: dict[str, Decimal]


def simulate_market(rng: random.Random) -> dict[date, Day]:
    days: dict[date, Day] = {}
    cpi = CPI_BASE
    eur_dev, gbp_dev = math.log(1.07 / 1.10), math.log(1.21 / 1.27)
    wrld, eurx, govb, eucb = 80.0, 55.0, 95.0, 100.0
    mmusd, mmeur = 1.0, 1.0

    def walk(value: float, drift: float, vol: float) -> float:
        dt = 1 / 365
        return value * math.exp((drift - vol * vol / 2) * dt + vol * math.sqrt(dt) * rng.gauss(0, 1))

    d = START
    while d <= END:
        if d > START:
            cpi *= (1 + interp(INFLATION_KNOTS, d)) ** (1 / 30.4)
            common = rng.gauss(0, 0.0030)
            eur_dev = 0.997 * eur_dev + common + rng.gauss(0, 0.0015)
            gbp_dev = 0.997 * gbp_dev + 0.8 * common + rng.gauss(0, 0.0025)
            wrld = walk(wrld, 0.14, 0.13)
            eurx = walk(eurx, 0.11, 0.15)
            govb = walk(govb, 0.040, 0.05)
            eucb = walk(eucb, 0.032, 0.04)
            mmusd *= 1 + 0.046 / 365
            mmeur *= 1 + 0.030 / 365
        days[d] = Day(
            eur=D(1.10 * math.exp(eur_dev), "0.0001"),
            gbp=D(1.27 * math.exp(gbp_dev), "0.0001"),
            cpi=D(cpi, "0.001"),
            real_factor=D(CPI_BASE / cpi, "0.000001"),
            prices={
                "WRLD": D(wrld),
                "EURX": D(eurx),
                "GOVB": D(govb),
                "EUCB": D(eucb),
                "MMUSD": D(mmusd, "0.000001"),
                "MMEUR": D(mmeur, "0.000001"),
            },
        )
        d += timedelta(days=1)
    return days


INSTRUMENT_CURRENCY = {"WRLD": "USD", "EURX": "EUR", "GOVB": "USD", "EUCB": "EUR", "MMUSD": "USD", "MMEUR": "EUR"}
PARITY = {"LEVUSD": "USD"}

COMMODITIES = [
    ("USD", "US dollar"),
    ("EUR", "Euro"),
    ("GBP", "Pound sterling"),
    ("USD_REAL", "Lens: dollars of the price index base date"),
    ("WRLD", "World equity fund"),
    ("EURX", "European equity fund"),
    ("GOVB", "Government bond fund"),
    ("EUCB", "Euro corporate bond"),
    ("MMUSD", "Dollar money-market fund"),
    ("MMEUR", "Euro money-market fund"),
    ("LEVUSD", "Leveraged managed account, 1 unit = 1 USD of net capital"),
]

ASSET_ACCOUNTS = [
    ("Assets:Broker:Alpha:WRLD", "WRLD"), ("Assets:Broker:Alpha:EURX", "EURX"),
    ("Assets:Broker:Alpha:MMUSD", "MMUSD"), ("Assets:Broker:Alpha:Cash:USD", "USD"),
    ("Assets:Broker:Alpha:Cash:EUR", "EUR"),
    ("Assets:Broker:Beta:WRLD", "WRLD"), ("Assets:Broker:Beta:GOVB", "GOVB"),
    ("Assets:Broker:Beta:EUCB", "EUCB"), ("Assets:Broker:Beta:LEVUSD", "LEVUSD"),
    ("Assets:Broker:Beta:Cash:USD", "USD"), ("Assets:Broker:Beta:Cash:EUR", "EUR"),
    ("Assets:Broker:Gamma:MMUSD", "MMUSD"), ("Assets:Broker:Gamma:MMEUR", "MMEUR"),
    ("Assets:Broker:Gamma:FixedTerm:USD", "USD"), ("Assets:Broker:Gamma:Cash:USD", "USD"),
    ("Assets:Broker:Gamma:Cash:EUR", "EUR"),
]
OTHER_ACCOUNTS = [
    "Equity:Funding:Alpha", "Equity:Funding:Beta", "Equity:Funding:Gamma",
    "Equity:Reconciliation", "Income:Contributions", "Income:Capital-Gains",
    "Income:Dividends", "Income:Yield", "Expenses:Commissions",
]


# ─── Book keeping ─────────────────────────────────────────────────────────────


@dataclass
class Book:
    """Generated entries plus the state the generator needs to keep them valid."""

    entries: list[tuple[date, int, str]] = field(default_factory=list)
    units: dict[str, Decimal] = field(default_factory=dict)          # account -> units
    lots: dict[str, list[list]] = field(default_factory=dict)        # account -> [[qty, cost, date]]
    funding: dict[tuple[str, str], Decimal] = field(default_factory=dict)  # (broker, ccy) -> cash
    seq: int = 0

    def add(self, d: date, text: str) -> None:
        self.seq += 1
        self.entries.append((d, self.seq, text.rstrip() + "\n"))

    def move(self, account: str, qty: Decimal) -> None:
        self.units[account] = self.units.get(account, Decimal(0)) + qty

    # Each method writes one transaction in the shape the agent runbook uses.

    def contribute(self, d: date, account: str, amount: Decimal, ccy: str, note: str) -> None:
        self.add(d, f'{d} * "Contribution: {note}" ^contribution\n'
                    f"  {account:<40} {amount} {ccy}\n"
                    f"  Income:Contributions")
        if account.startswith("Equity:Funding:"):
            key = (account.split(":")[-1], ccy)
            self.funding[key] = self.funding.get(key, Decimal(0)) + amount
        else:
            self.move(account, amount)

    def fund_broker(self, d: date, broker: str, need: Decimal, ccy: str) -> None:
        """Contribute what the broker's settlement funding lacks for a purchase of `need`."""
        have = self.funding.get((broker, ccy), Decimal(0))
        if need > have:
            self.contribute(d, f"Equity:Funding:{broker}", D(need - have), ccy, f"{broker} settlement")

    def buy(self, d: date, broker: str, ticker: str, qty: Decimal, price: Decimal, ccy: str,
            commission: Decimal = Decimal(0)) -> None:
        account = f"Assets:Broker:{broker}:{ticker}"
        cost = qty * price + commission
        self.fund_broker(d, broker, cost, ccy)
        lines = [f'{d} * "Buy {ticker} on {broker}" ^buy',
                 f"  {account:<40} {qty} {ticker} {{{price} {ccy}}}"]
        if commission:
            lines.append(f"  {'Expenses:Commissions':<40} {commission} {ccy}")
        lines.append(f"  Equity:Funding:{broker}")
        self.add(d, "\n".join(lines))
        self.funding[(broker, ccy)] -= cost
        self.move(account, qty)
        self.lots.setdefault(account, []).append([qty, price, d])

    def sell(self, d: date, broker: str, ticker: str, qty: Decimal, price: Decimal, ccy: str) -> None:
        account = f"Assets:Broker:{broker}:{ticker}"
        proceeds = qty * price
        self.add(d, f'{d} * "Sell {ticker} on {broker}" ^sell\n'
                    f"  {account:<40} -{qty} {ticker} {{}} @ {price} {ccy}\n"
                    f"  {'Equity:Funding:' + broker:<40} {proceeds} {ccy}\n"
                    f"  Income:Capital-Gains")
        self.funding[(broker, ccy)] = self.funding.get((broker, ccy), Decimal(0)) + proceeds
        self.move(account, -qty)
        self._consume_fifo(account, qty)

    def _consume_fifo(self, account: str, qty: Decimal) -> list[list]:
        taken = []
        lots = self.lots[account]
        while qty > 0:
            lot = lots[0]
            n = min(lot[0], qty)
            taken.append([n, lot[1], lot[2]])
            lot[0] -= n
            qty -= n
            if lot[0] == 0:
                lots.pop(0)
        return taken

    def transfer_first_lot(self, d: date, ticker: str, src: str, dst: str, ccy: str) -> None:
        src_acct, dst_acct = f"Assets:Broker:{src}:{ticker}", f"Assets:Broker:{dst}:{ticker}"
        qty, cost, acquired = self.lots[src_acct][0]
        self.add(d, f'{d} * "Transfer {ticker} {src} to {dst}" ^transfer\n'
                    f"  {src_acct:<40} -{qty} {ticker} {{}}\n"
                    f"  {dst_acct:<40} {qty} {ticker} {{{cost} {ccy}, {acquired}}}")
        self._consume_fifo(src_acct, qty)
        self.lots.setdefault(dst_acct, []).insert(0, [qty, cost, acquired])
        self.move(src_acct, -qty)
        self.move(dst_acct, qty)

    def subscribe(self, d: date, broker: str, fund: str, amount: Decimal, nav: Decimal, ccy: str) -> None:
        units = D(amount / nav, "0.000001")
        account = f"Assets:Broker:{broker}:{fund}"
        cash = f"Assets:Broker:{broker}:Cash:{ccy}"
        self.add(d, f'{d} * "Subscribe {fund} on {broker}" ^fund-sub\n'
                    f"  {account:<40} {units} {fund} {{{nav} {ccy}}}\n"
                    f"  {cash:<40} -{amount} {ccy}")
        self.move(account, units)
        self.move(cash, -amount)

    def redeem(self, d: date, broker: str, fund: str, units: Decimal, nav: Decimal, ccy: str) -> None:
        account = f"Assets:Broker:{broker}:{fund}"
        cash = f"Assets:Broker:{broker}:Cash:{ccy}"
        proceeds = D(units * nav)
        self.add(d, f'{d} * "Redeem {fund} on {broker}" ^fund-redeem\n'
                    f"  {account:<40} -{units} {fund} {{}} @ {nav} {ccy}\n"
                    f"  {cash:<40} {proceeds} {ccy}\n"
                    f"  Income:Capital-Gains")
        self.move(account, -units)
        self.move(cash, proceeds)

    def exchange(self, d: date, broker: str, quantity: Decimal, ccy: str, rate: Decimal, paid: str) -> None:
        """Buy `quantity` of `ccy` at `rate` units of `paid` each, out of the broker's cash."""
        cost = quantity * rate
        source = f"Assets:Broker:{broker}:Cash:{paid}"
        target = f"Assets:Broker:{broker}:Cash:{ccy}"
        self.add(d, f'{d} * "Exchange {paid} to {ccy} on {broker}" ^fx\n'
                    f"  {source:<40} -{cost} {paid}\n"
                    f"  {target:<40} {quantity} {ccy} @ {rate} {paid}")
        self.move(source, -cost)
        self.move(target, quantity)

    def cash_transfer(self, d: date, src: str, dst: str, amount: Decimal, ccy: str, note: str) -> None:
        self.add(d, f'{d} * "{note}"\n'
                    f"  {src:<40} -{amount} {ccy}\n"
                    f"  {dst:<40} {amount} {ccy}")
        self.move(src, -amount)
        self.move(dst, amount)

    def income(self, d: date, account: str, amount: Decimal, ccy: str, source: str, note: str, tag: str) -> None:
        self.add(d, f'{d} * "{note}" ^{tag}\n'
                    f"  {account:<40} {amount} {ccy}\n"
                    f"  {source}")
        self.move(account, amount)

    def parity(self, d: date, account: str, units: Decimal, counter: str, note: str, tag: str) -> None:
        commodity = account.split(":")[-1]
        self.add(d, f'{d} * "{note}" ^{tag}\n'
                    f"  {account:<40} {units} {commodity} @ 1.00 {PARITY[commodity]}\n"
                    f"  {counter}")
        self.move(account, units)


# ─── Activity ─────────────────────────────────────────────────────────────────

EMERGENCY_TARGET = 6000
HOME_TARGET = 25000


def months():
    y, m = START.year, START.month
    while date(y, m, 1) <= END:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def generate_activity(market: dict[date, Day], rng: random.Random) -> Book:
    book = Book()
    px = lambda d, t: market[d].prices[t]  # noqa: E731

    def buy_units(d: date, broker: str, ticker: str, budget_usd: float, fee: str | None = None) -> None:
        """Spend about `budget_usd` on whole units, contributing in the instrument's currency."""
        ccy = INSTRUMENT_CURRENCY[ticker]
        budget = budget_usd / (float(market[d].eur) if ccy == "EUR" else 1.0)
        price = px(d, ticker)
        qty = Decimal(int(budget // float(price)))
        if qty > 0:
            commission = D(qty * price * Decimal(fee)) if fee else Decimal(0)
            book.buy(d, broker, ticker, qty, price, ccy, commission=commission)

    def save_into_fund(d: date, broker: str, fund: str, budget_usd: float) -> None:
        """Contribute cash to the broker and subscribe it into a money-market fund."""
        ccy = INSTRUMENT_CURRENCY[fund]
        amount = D(budget_usd / (float(market[d].eur) if ccy == "EUR" else 1.0))
        book.contribute(d, f"Assets:Broker:{broker}:Cash:{ccy}", amount, ccy, f"{broker} savings")
        book.subscribe(d, broker, fund, amount, px(d, fund), ccy)

    for i, (y, m) in enumerate(months()):
        day = next_weekday(date(y, m, 5))
        if day > END:
            break
        budget = 720 + 8 * i
        month_end = min(last_weekday_of_month(y, m), END)

        # Alpha: world equity every month (with commission), European equity most months.
        buy_units(day, "Alpha", "WRLD", budget * 0.38, fee="0.004")
        if rng.random() < 0.8:
            buy_units(day, "Alpha", "EURX", budget * 0.20)

        # Beta: bonds, alternating government (USD) and euro corporate.
        buy_units(day, "Beta", "GOVB" if i % 2 == 0 else "EUCB", budget * 0.33)

        # Dollar savings: the emergency fund at Gamma until it covers its goal, then the
        # home deposit at Alpha.
        held = float(book.units.get("Assets:Broker:Gamma:MMUSD", Decimal(0)) * px(day, "MMUSD"))
        broker = "Gamma" if held < EMERGENCY_TARGET * 1.08 else "Alpha"
        save_into_fund(day, broker, "MMUSD", budget * 0.20)

        # Euro reserve.
        save_into_fund(day, "Gamma", "MMEUR", budget * 0.06)

        # Dollar term deposit: quarterly placement, interest at every month end.
        if m in (1, 4, 7, 10):
            amount = D(budget * 0.26)
            book.contribute(day, "Assets:Broker:Gamma:Cash:USD", amount, "USD", "Gamma term deposit")
            book.cash_transfer(day, "Assets:Broker:Gamma:Cash:USD", "Assets:Broker:Gamma:FixedTerm:USD", amount,
                               "USD", "Term deposit placement on Gamma")
        fixed = book.units.get("Assets:Broker:Gamma:FixedTerm:USD", Decimal(0))
        if fixed > 0:
            book.income(month_end, "Assets:Broker:Gamma:FixedTerm:USD", D(float(fixed) * 0.043 / 12), "USD",
                        "Income:Yield", "Term deposit interest on Gamma", "yield")

        # Leveraged managed account: opened once, monthly result accrues as parity units.
        if (y, m) == (2023, 2):
            amount = Decimal("2500.00")
            book.fund_broker(day, "Beta", amount, "USD")
            book.parity(day, "Assets:Broker:Beta:LEVUSD", amount, "Equity:Funding:Beta",
                        "Open leveraged managed account on Beta", "buy")
            book.funding[("Beta", "USD")] -= amount
        levered = book.units.get("Assets:Broker:Beta:LEVUSD", Decimal(0))
        if levered > 0 and (y, m) > (2023, 2):
            result = D(float(levered) * rng.gauss(0.007, 0.025))
            book.parity(month_end, "Assets:Broker:Beta:LEVUSD", result, "Income:Yield",
                        "Leveraged account monthly result", "yield")

        # Dividends and coupons.
        world = book.units.get("Assets:Broker:Alpha:WRLD", Decimal(0))
        if m in (3, 6, 9, 12) and world > 0:
            book.income(day, "Assets:Broker:Alpha:Cash:USD", D(world * px(day, "WRLD") * Decimal("0.004")), "USD",
                        "Income:Dividends", "Dividend WRLD on Alpha", "dividend")
        government = book.units.get("Assets:Broker:Beta:GOVB", Decimal(0))
        if m in (1, 7) and government > 0:
            book.income(day, "Assets:Broker:Beta:Cash:USD", D(government * Decimal("1.60")), "USD",
                        "Income:Dividends", "Coupon GOVB on Beta", "dividend")
        corporate = book.units.get("Assets:Broker:Beta:EUCB", Decimal(0))
        if m == 4 and corporate > 0:
            book.income(day, "Assets:Broker:Beta:Cash:EUR", D(corporate * Decimal("3.40")), "EUR",
                        "Income:Dividends", "Coupon EUCB on Beta", "dividend")

        # June: part of the euro reserve moves into the dollar emergency fund.
        if m == 6:
            units = D(book.units["Assets:Broker:Gamma:MMEUR"] * Decimal("0.20"), "0.000001")
            book.redeem(day, "Gamma", "MMEUR", units, px(day, "MMEUR"), "EUR")
            euros = book.units["Assets:Broker:Gamma:Cash:EUR"]
            rate = D(1 / float(market[day].eur), "0.0001")
            dollars = (euros / rate).quantize(Decimal("0.01"), ROUND_DOWN)
            book.exchange(day, "Gamma", dollars, "USD", rate, "EUR")
            amount = book.units["Assets:Broker:Gamma:Cash:USD"].quantize(Decimal("0.01"), ROUND_DOWN)
            book.subscribe(day, "Gamma", "MMUSD", amount, px(day, "MMUSD"), "USD")

        # December: the dollar coupons collected at Beta are exchanged into euros.
        dollars = book.units.get("Assets:Broker:Beta:Cash:USD", Decimal(0))
        if m == 12 and dollars > 0:
            rate = market[day].eur
            euros = (dollars / rate).quantize(Decimal("0.01"), ROUND_DOWN)
            book.exchange(day, "Beta", euros, "EUR", rate, "USD")

        # Occasional disposals, one transfer between brokers and a partial withdrawal.
        if (y, m) in ((2024, 3), (2025, 9)):
            qty = Decimal(int(book.units["Assets:Broker:Alpha:EURX"] * Decimal("0.25")))
            book.sell(day, "Alpha", "EURX", qty, px(day, "EURX"), "EUR")
        if (y, m) == (2025, 4):
            qty = Decimal(int(book.units["Assets:Broker:Beta:GOVB"] / 3))
            book.sell(day, "Beta", "GOVB", qty, px(day, "GOVB"), "USD")
        if (y, m) == (2026, 2):
            qty = Decimal(int(book.units["Assets:Broker:Alpha:WRLD"] * Decimal("0.1")))
            book.sell(day, "Alpha", "WRLD", qty, px(day, "WRLD"), "USD")
        if (y, m) == (2025, 6):
            book.transfer_first_lot(day + timedelta(days=1), "WRLD", "Alpha", "Beta", "USD")
        if (y, m) == (2024, 6):
            amount = D(book.units["Assets:Broker:Beta:LEVUSD"] * Decimal("0.25"))
            book.parity(day, "Assets:Broker:Beta:LEVUSD", -amount, "Equity:Funding:Beta",
                        "Partial withdrawal from leveraged account on Beta", "sell")
            book.funding[("Beta", "USD")] = book.funding.get(("Beta", "USD"), Decimal(0)) + amount

    return book


# ─── Writers ──────────────────────────────────────────────────────────────────

HEADER = "; Synthetic demo data generated by scripts/generate_demo.py. Do not edit by hand.\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_ledger(out: Path, book: Book, years: list[int]) -> None:
    main = [HEADER, 'option "title" "Blue Ledger demo portfolio"',
            'option "operating_currency" "USD"', 'option "operating_currency" "EUR"',
            'option "booking_method" "FIFO"', "",
            'include "accounts.beancount"']
    main += [f'include "{y}.beancount"' for y in years]
    main += [f'include "../prices/{y}.beancount"' for y in years]
    write(out / "ledger" / "main.beancount", "\n".join(main) + "\n")

    acc = [HEADER]
    for commodity, name in COMMODITIES:
        acc.append(f"{START} commodity {commodity}\n  name: \"{name}\"")
    acc.append("")
    for account, commodity in ASSET_ACCOUNTS:
        acc.append(f"{START} open {account:<40} {commodity}")
    for account in OTHER_ACCOUNTS:
        acc.append(f"{START} open {account}")
    write(out / "ledger" / "accounts.beancount", "\n".join(acc) + "\n")

    for y in years:
        body = [HEADER] + [text for d, _, text in sorted(book.entries) if d.year == y]
        write(out / "ledger" / f"{y}.beancount", "\n".join(body))


def price_dates(market: dict[date, Day]) -> list[date]:
    return [d for d in market if d == START or d.weekday() == 4 or d == END]


def write_prices(out: Path, market: dict[date, Day], years: list[int]) -> None:
    cfg = lenses.parse(LENSES)
    by_year: dict[int, list[str]] = {y: [HEADER] for y in years}
    for d in price_dates(market):
        day = market[d]
        lines = by_year[d.year]
        rates = {"EUR": day.eur, "GBP": day.gbp}
        for commodity, amount, ccy in pricebook.bridge_prices(cfg, rates, day.real_factor, PARITY):
            lines.append(pricebook.price_line(d.isoformat(), commodity, amount, ccy))
        for ticker, ccy in INSTRUMENT_CURRENCY.items():
            lines.append(pricebook.price_line(d.isoformat(), ticker, day.prices[ticker], ccy))
    for y, lines in by_year.items():
        write(out / "prices" / f"{y}.beancount", "\n".join(lines) + "\n")


def dump_yaml(path: Path, comment: str, data: dict) -> None:
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    write(path, comment + text)


LENSES = {
    "base": "USD",
    "planning": "USD",
    "timezone": "America/New_York",
    "market_calendar": "US",
    "lenses": [
        {"id": "USD", "label": "US dollars", "symbol": "$", "kind": "base",
         "note": "Nominal dollars at the valuation date."},
        {"id": "EUR", "label": "Euros", "symbol": "€", "kind": "rate",
         "note": "European Central Bank reference rate.",
         "sources": [{"source": "frankfurter", "from": "EUR", "to": "USD"}]},
        {"id": "GBP", "label": "Pounds sterling", "symbol": "£", "kind": "rate",
         "note": "European Central Bank reference rate.",
         "sources": [{"source": "frankfurter", "from": "GBP", "to": "USD"}]},
        {"id": "USD_REAL", "label": "Dollars of Jan 2023", "symbol": "$", "kind": "real",
         "note": "Dollars adjusted for US consumer price inflation.",
         "base_date": config.DEMO_START, "index_base": CPI_BASE, "sources": [{"source": "bls_cpi"}]},
    ],
    "benchmarks": [
        {"id": "inflation", "kind": "inflation", "label": "US inflation"},
        {"id": "cash", "kind": "cash", "label": "Uninvested cash"},
    ],
}

BUCKETS = {
    "buckets": {
        "global_equity": {"label": "Global equity", "type": "equity", "color": "#3b82f6",
                          "accounts": ["Assets:Broker:Alpha:WRLD", "Assets:Broker:Beta:WRLD"]},
        "european_equity": {"label": "European equity", "type": "equity", "color": "#8b5cf6",
                            "accounts": ["Assets:Broker:Alpha:EURX"]},
        "bonds": {"label": "Bonds and credit", "type": "fixed_income", "color": "#f59e0b",
                  "accounts": ["Assets:Broker:Beta:GOVB", "Assets:Broker:Beta:EUCB",
                               "Assets:Broker:Beta:LEVUSD"]},
        "dollar_reserve": {"label": "Dollar reserve", "type": "money_market", "color": "#06b6d4",
                           "accounts": ["Assets:Broker:Gamma:MMUSD", "Assets:Broker:Alpha:MMUSD",
                                        "Assets:Broker:Gamma:FixedTerm:USD"]},
        "euro_reserve": {"label": "Euro reserve", "type": "money_market", "color": "#10b981",
                         "accounts": ["Assets:Broker:Gamma:MMEUR"]},
        "cash": {"label": "Operating cash", "type": "cash", "color": "#94a3b8",
                 "accounts": [a for a, _ in ASSET_ACCOUNTS if ":Cash:" in a]},
    },
    "display": {
        "commodities": {
            "WRLD": {"label": "World equity fund", "color": "#3b82f6"},
            "EURX": {"label": "European equity fund", "color": "#8b5cf6"},
            "GOVB": {"label": "Government bond fund", "color": "#f59e0b"},
            "EUCB": {"label": "Euro corporate bond", "color": "#f97316"},
            "LEVUSD": {"label": "Leveraged account", "color": "#ef4444"},
            "MMUSD": {"label": "Dollar money market", "color": "#06b6d4"},
            "MMEUR": {"label": "Euro money market", "color": "#10b981"},
        },
    },
}

PLAN = {
    "planning_lens": "USD",
    "lenses": ["USD", "EUR", "USD_REAL"],
    "benchmark": "inflation",
    "savings_per_month": 800,
    "goals": [
        {"id": "emergency", "name": "Emergency fund", "amount": EMERGENCY_TARGET,
         "accounts": ["Assets:Broker:Gamma:MMUSD"], "note": "Same-day money. Funded first."},
        {"id": "home", "name": "Home deposit", "amount": HOME_TARGET,
         "accounts": ["Assets:Broker:Alpha:MMUSD", "Assets:Broker:Gamma:FixedTerm:USD"],
         "note": "Held in money markets and term deposits until it is spent."},
    ],
    "rules": [
        {"id": "europe_equity_cap", "kind": "max_pct", "bucket": "european_equity", "cap_pct": 8,
         "note": "A single region stays a satellite position."},
        {"id": "bonds_range", "kind": "pct_range", "bucket": "bonds",
         "target_pct_low": 15, "target_pct_high": 20,
         "note": "Direction, not a limit: reduce credit exposure over time."},
        {"id": "euro_reserve_band", "kind": "amount_band", "bucket": "euro_reserve",
         "floor": 1000, "cap": 5000, "suspended": False,
         "note": "Enough euros for upcoming European expenses; above the cap, move the excess to dollars."},
    ],
    "targets": {
        "global_equity": {"phase": "grow", "after_goal": "home",
                          "note": "Main growth engine once the home deposit is complete."},
        "bonds": {"phase": "reduce", "start_pct": 34, "target_pct_low": 15, "target_pct_high": 20,
                  "note": "Reduce by directing new money elsewhere, not by selling at a loss."},
        "euro_reserve": {"phase": "operational", "rule": "euro_reserve_band",
                         "note": "Sized in the planning currency at the day's rate."},
        "european_equity": {"phase": "monitor", "cap_pct": 8, "note": "Only the cap matters."},
    },
    "notes": [
        "Goals are funded in order: the emergency fund, then the home deposit.",
        "Goal ETAs divide the remaining gap by the monthly savings; they are estimates.",
    ],
}

PRICING = {
    "instruments": {
        "WRLD": [{"source": "data912", "panel": "usa_stocks", "symbol": "WRLD", "currency": "USD"}],
        "GOVB": [{"source": "data912", "panel": "usa_stocks", "symbol": "GOVB", "currency": "USD"}],
    },
    "parity_instruments": PARITY,
}

DERIVED_HEADER = HEADER.replace(";", "#")


def write_configs(out: Path) -> None:
    dump_yaml(out / "lenses.yaml",
              "# Currency lenses and benchmarks. See scripts/lenses.py.\n" + DERIVED_HEADER, LENSES)
    dump_yaml(out / "buckets.yaml",
              "# Bucket membership (accounts in no bucket count as 'unmapped') and UI display.\n" + DERIVED_HEADER,
              BUCKETS)
    dump_yaml(out / "plan.yaml",
              "# Lens choices, savings goals, allocation rules and targets. See scripts/portfolio.py.\n"
              + DERIVED_HEADER,
              PLAN)
    dump_yaml(out / "pricing.yaml",
              "# Price sources per instrument for scripts/fetch_prices.py. The demo tickers are\n"
              "# fictional, so live sources do not know them; a real setup lists real symbols.\n"
              + DERIVED_HEADER,
              PRICING)


def write_derived(out: Path) -> None:
    """Files computed by the engine from the generated ledger: contributions, snapshots, check."""
    os.environ["LEDGER_FILE"] = str(out / "ledger" / "main.beancount")
    os.environ["LENSES_FILE"] = str(out / "lenses.yaml")
    os.environ["FX_HISTORY_CSV"] = str(out / "fx_history.csv")
    os.environ["CONTRIBUTIONS_CSV"] = str(out / "contributions.csv")
    os.environ["VALUATION_DATE"] = config.DEMO_END

    from scripts import portfolio, snapshot, sync_contributions
    from scripts.check import net_contributions

    entries, options = portfolio.load_ledger()
    cfg = lenses.load()

    (out / "contributions.csv").unlink(missing_ok=True)
    sync_contributions.sync_contributions()

    lines = [
        json.dumps(snapshot.make_record(entries, options, cfg, d.isoformat()))
        for d in sorted({e.date for e in entries if e.__class__.__name__ == "Price"})
    ]
    write(out / "snapshots" / "portfolio_log.jsonl", "\n".join(lines) + "\n")

    summary = portfolio.compute_summary(entries, options, cfg.planning, as_of=config.DEMO_END)
    contributions = net_contributions(entries)
    check = {
        "baseline": {
            "date": config.DEMO_END,
            "cost": summary["invested"],
            "value": summary["current"],
            "contributions": {c: round(v, 2) for c, v in sorted(contributions.items())},
        },
        "band_pct": 15,
        "plug_max": 300,
        "required_accounts": [a for a, _ in ASSET_ACCOUNTS if ":Cash:" not in a],
        "forbidden_commodities": [],
        "min_contribution_years": 4,
        "max_price_age_business_days": 2,
    }
    dump_yaml(out / "check.yaml", "# Baselines and thresholds for scripts/check.py.\n" + DERIVED_HEADER, check)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the synthetic demo dataset.")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--out", type=Path, default=config.DEMO_DIR)
    args = parser.parse_args(argv)

    out = args.out.resolve()
    for sub in ("ledger", "prices", "snapshots"):
        shutil.rmtree(out / sub, ignore_errors=True)

    rng = random.Random(args.seed)
    market = simulate_market(rng)
    book = generate_activity(market, rng)
    years = list(range(START.year, END.year + 1))

    write_ledger(out, book, years)
    write_prices(out, market, years)
    write_configs(out)
    write_derived(out)
    (out / ".gitkeep").unlink(missing_ok=True)
    print(f"[OK] demo written to {out} ({len(book.entries)} transactions, seed {args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
