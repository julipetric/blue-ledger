#!/usr/bin/env python3
"""Generate the synthetic demo dataset in demo/.

Everything is fictional: three generic brokers (Alpha, Beta, Gamma) and invented tickers
that keep the instrument classes of the Argentine market. The output depends only on the
seed, so two runs with the same seed write byte-identical files.

Market (simulated every calendar day, 2023-01-01 to 2026-11-30):
- A monthly inflation path that climbs through 2023, peaks after a one-off devaluation in
  December 2023 and then falls; the CER index compounds it.
- MEP follows a crawling devaluation trend with that jump and mean-reverting noise; CCL
  and the informal (blue) rate keep a fluctuating gap above it.
- Instruments by seeded random walk: GLBX (foreign-equity CEDEAR, follows a USD index at
  CCL), ANDES (local equity), HDB30 (hard-dollar sovereign bond, priced in USD), TXC27
  (CER-linked bond), MMARS (peso money-market fund, NAV accrues below inflation), FUSD
  (USD fund), a fixed-term deposit, and LEVAR (parity unit of a leveraged managed
  account: 1 LEVAR = 1 ARS of net capital).

Price directives are written every Friday and on the last day; transactions use the
simulated price of their own day.

Activity covers the eight transaction types: buys, FIFO sells with automatic capital
gain, a transfer between brokers, fund subscriptions and redemptions, FX conversions,
dividends and coupons, and yield accrual (cash interest and parity units), funded by
monthly contributions.

Outputs: demo/ledger/ (main, accounts, one journal per year), demo/prices/ (one file per
year), plan.yaml, buckets.yaml, pricing.yaml, check.yaml, snapshots/portfolio_log.jsonl,
fx_history.csv, contributions.csv.

Usage:
    uv run python scripts/generate_demo.py [--seed 42] [--out demo]
"""

from __future__ import annotations

import argparse
import math
import os
import random
import shutil
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import yaml

from scripts import config, pricebook

START = date.fromisoformat(config.DEMO_START)
END = date.fromisoformat(config.DEMO_END)
CER_BASE_DATE = START
DEVALUATION_DAY = date(2023, 12, 13)

# (date, monthly rate) knots; values in between are interpolated linearly.
INFLATION_KNOTS = [
    (date(2023, 1, 1), 0.060), (date(2023, 7, 1), 0.065), (date(2023, 9, 1), 0.120),
    (date(2023, 12, 1), 0.250), (date(2024, 2, 1), 0.130), (date(2024, 5, 1), 0.045),
    (date(2024, 12, 1), 0.027), (date(2025, 6, 1), 0.022), (date(2026, 11, 30), 0.019),
]
CRAWL_KNOTS = [
    (date(2023, 1, 1), 0.065), (date(2023, 11, 30), 0.060), (date(2024, 1, 1), 0.020),
    (date(2024, 12, 1), 0.012), (date(2025, 6, 1), 0.012), (date(2026, 11, 30), 0.005),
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
    mep: Decimal
    ccl: Decimal
    blue: Decimal
    cer: Decimal
    inflation_m: float
    real_factor: Decimal
    prices: dict[str, Decimal]


def simulate_market(rng: random.Random) -> dict[date, Day]:
    days: dict[date, Day] = {}
    trend = 1.0
    dev = 0.0
    ccl_gap, blue_gap = 0.04, 0.03
    cer = 1.0
    glbx_index, andes_usd, hdb30, txc_real = 50.0, 3.2, 0.30, 0.0
    mmars, fusd = 100.0, 1.0

    def walk(value: float, drift: float, vol: float) -> float:
        dt = 1 / 365
        return value * math.exp((drift - vol * vol / 2) * dt + vol * math.sqrt(dt) * rng.gauss(0, 1))

    d = START
    while d <= END:
        infl = interp(INFLATION_KNOTS, d)
        cer *= (1 + infl) ** (1 / 30.4)
        trend *= (1 + interp(CRAWL_KNOTS, d)) ** (1 / 30.4)
        if d == DEVALUATION_DAY:
            trend *= 1.30
        dev = 0.92 * dev + rng.gauss(0, 0.006)
        ccl_gap = min(max(0.95 * ccl_gap + 0.05 * 0.04 + rng.gauss(0, 0.004), 0.005), 0.10)
        blue_gap = min(max(0.95 * blue_gap + 0.05 * 0.03 + rng.gauss(0, 0.006), -0.06), 0.15)
        mep = 340.0 * trend * math.exp(dev)
        ccl = mep * (1 + ccl_gap)
        blue = mep * (1 + blue_gap)

        glbx_index = walk(glbx_index, 0.09, 0.16)
        andes_usd = walk(andes_usd, 0.12, 0.38)
        hdb30 = walk(hdb30, 0.20, 0.22)
        txc_real = 0.97 * txc_real + rng.gauss(0, 0.004)
        mmars *= 1 + infl * 0.85 / 30.4
        fusd *= 1 + 0.04 / 365

        mep_d, ccl_d = D(mep), D(ccl)
        days[d] = Day(
            mep=mep_d,
            ccl=ccl_d,
            blue=D(blue),
            cer=D(cer, "0.000001"),
            inflation_m=infl,
            real_factor=D(1 / cer, "0.000001"),
            prices={
                "GLBX": D(glbx_index * float(ccl_d) / 10),
                "ANDES": D(andes_usd * float(mep_d)),
                "HDB30": D(hdb30, "0.0001"),
                "TXC27": D(100 * cer * math.exp(txc_real)),
                "MMARS": D(mmars, "0.0001"),
                "FUSD": D(fusd, "0.000001"),
            },
        )
        d += timedelta(days=1)
    return days


INSTRUMENT_CURRENCY = {"GLBX": "ARS", "ANDES": "ARS", "HDB30": "USD", "TXC27": "ARS", "MMARS": "ARS", "FUSD": "USD"}
PARITY = {"LEVAR": "ARS"}

COMMODITIES = [
    ("ARS", "Argentine peso"),
    ("USD", "US dollar cash"),
    ("USDMEP", "Lens: dollar at the MEP rate"),
    ("USDCCL", "Lens: dollar at the CCL rate"),
    ("ARS_REAL", "Lens: pesos of the CER base date"),
    ("GLBX", "Global index CEDEAR"),
    ("ANDES", "Local equity"),
    ("HDB30", "Hard-dollar sovereign bond"),
    ("TXC27", "CER-linked sovereign bond"),
    ("MMARS", "Peso money-market fund"),
    ("FUSD", "Dollar fund"),
    ("LEVAR", "Leveraged managed account, 1 unit = 1 ARS of net capital"),
]

ASSET_ACCOUNTS = [
    ("Assets:Broker:Alpha:GLBX", "GLBX"), ("Assets:Broker:Alpha:ANDES", "ANDES"),
    ("Assets:Broker:Alpha:FUSD", "FUSD"), ("Assets:Broker:Alpha:Cash:ARS", "ARS"),
    ("Assets:Broker:Alpha:Cash:USD", "USD"),
    ("Assets:Broker:Beta:GLBX", "GLBX"), ("Assets:Broker:Beta:HDB30", "HDB30"),
    ("Assets:Broker:Beta:TXC27", "TXC27"), ("Assets:Broker:Beta:LEVAR", "LEVAR"),
    ("Assets:Broker:Beta:Cash:ARS", "ARS"), ("Assets:Broker:Beta:Cash:USD", "USD"),
    ("Assets:Broker:Gamma:MMARS", "MMARS"), ("Assets:Broker:Gamma:FUSD", "FUSD"),
    ("Assets:Broker:Gamma:FixedTerm:ARS", "ARS"), ("Assets:Broker:Gamma:Cash:ARS", "ARS"),
    ("Assets:Broker:Gamma:Cash:USD", "USD"),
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

    def fx_to_usd(self, d: date, broker: str, usd: Decimal, rate: Decimal, lens: str) -> None:
        ars = usd * rate
        self.add(d, f'{d} * "FX ARS to USD ({lens}) on {broker}" ^fx\n'
                    f"  {'Assets:Broker:' + broker + ':Cash:ARS':<40} -{ars} ARS\n"
                    f"  {'Assets:Broker:' + broker + ':Cash:USD':<40} {usd} USD @ {rate} ARS")
        self.move(f"Assets:Broker:{broker}:Cash:ARS", -ars)
        self.move(f"Assets:Broker:{broker}:Cash:USD", usd)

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
                    f"  {account:<40} {units} {commodity} @ 1.00 ARS\n"
                    f"  {counter}")
        self.move(account, units)


# ─── Activity ─────────────────────────────────────────────────────────────────

CORE_TARGET_USD = 3000
RESERVE_TARGET_USD = 8000


def months():
    y, m = START.year, START.month
    while date(y, m, 1) <= END:
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def generate_activity(market: dict[date, Day], rng: random.Random) -> Book:
    book = Book()
    px = lambda d, t: market[d].prices[t]  # noqa: E731

    for i, (y, m) in enumerate(months()):
        day = next_weekday(date(y, m, 5))
        if day > END:
            break
        mkt = market[day]
        budget_usd = 300 + 7 * i
        to_ars = lambda usd: D(usd * float(mkt.mep))  # noqa: E731

        # Alpha: CEDEAR every month, local equity most months (commission on CEDEAR buys).
        glbx_price = px(day, "GLBX")
        qty = Decimal(int(float(to_ars(budget_usd * 0.42)) // float(glbx_price)))
        if qty > 0:
            book.buy(day, "Alpha", "GLBX", qty, glbx_price, "ARS", commission=D(qty * glbx_price * Decimal("0.005")))
        if rng.random() < 0.75:
            andes_price = px(day, "ANDES")
            qty = Decimal(int(float(to_ars(budget_usd * 0.18)) // float(andes_price)))
            if qty > 0:
                book.buy(day, "Alpha", "ANDES", qty, andes_price, "ARS")

        # Beta: sovereign bonds, alternating hard-dollar and CER-linked.
        if i % 2 == 0:
            price = px(day, "HDB30")
            qty = Decimal(int(budget_usd * 0.15 / float(price)))
            book.buy(day, "Beta", "HDB30", qty, price, "USD")
        else:
            price = px(day, "TXC27")
            qty = Decimal(int(float(to_ars(budget_usd * 0.15)) // float(price)))
            if qty > 0:
                book.buy(day, "Beta", "TXC27", qty, price, "ARS")

        # Gamma: pesos into the money-market fund; dollars into the USD ladder.
        peso_part = to_ars(budget_usd * 0.12)
        book.contribute(day, "Assets:Broker:Gamma:Cash:ARS", peso_part, "ARS", "Gamma pesos")
        book.subscribe(day, "Gamma", "MMARS", peso_part, px(day, "MMARS"), "ARS")

        usd_part = D(budget_usd * 0.18)
        ladder_broker = "Gamma" if book_value_usd(book, market, day, "Assets:Broker:Gamma:FUSD") < CORE_TARGET_USD else "Alpha"
        if y < 2025:
            # Pesos bought into dollars at MEP, then the USD fund.
            book.contribute(day, f"Assets:Broker:{ladder_broker}:Cash:ARS", usd_part * mkt.mep, "ARS", f"{ladder_broker} dollar savings")
            book.fx_to_usd(day, ladder_broker, usd_part, mkt.mep, "MEP")
        else:
            book.contribute(day, f"Assets:Broker:{ladder_broker}:Cash:USD", usd_part, "USD", f"{ladder_broker} dollar savings")
        book.subscribe(day, ladder_broker, "FUSD", usd_part, px(day, "FUSD"), "USD")

        # Fixed-term deposit: quarterly placement, interest at every month end.
        if m in (1, 4, 7, 10):
            amount = to_ars(budget_usd * 0.10)
            book.contribute(day, "Assets:Broker:Gamma:Cash:ARS", amount, "ARS", "Gamma fixed-term placement")
            book.cash_transfer(day, "Assets:Broker:Gamma:Cash:ARS", "Assets:Broker:Gamma:FixedTerm:ARS", amount, "ARS",
                               "Fixed-term deposit placement on Gamma")
        month_end = min(last_weekday_of_month(y, m), END)
        fixed = book.units.get("Assets:Broker:Gamma:FixedTerm:ARS", Decimal(0))
        if fixed > 0:
            interest = D(float(fixed) * market[month_end].inflation_m * 0.9)
            book.income(month_end, "Assets:Broker:Gamma:FixedTerm:ARS", interest, "ARS", "Income:Yield",
                        "Fixed-term interest on Gamma", "yield")

        # Leveraged managed account: opened once, monthly result accrues as parity units.
        if (y, m) == (2023, 2):
            amount = D(2500 * float(mkt.mep))
            book.fund_broker(day, "Beta", amount, "ARS")
            book.parity(day, "Assets:Broker:Beta:LEVAR", amount, "Equity:Funding:Beta",
                        "Open leveraged managed account on Beta", "buy")
            book.funding[("Beta", "ARS")] -= amount
        levar = book.units.get("Assets:Broker:Beta:LEVAR", Decimal(0))
        if levar > 0 and (y, m) > (2023, 2):
            result = D(float(levar) * (market[month_end].inflation_m * 0.95 + rng.gauss(0, 0.03)))
            book.parity(month_end, "Assets:Broker:Beta:LEVAR", result, "Income:Yield",
                        "Leveraged account monthly result", "yield")

        # Dividends and coupons.
        alpha_andes = book.units.get("Assets:Broker:Alpha:ANDES", Decimal(0))
        if m == 5 and alpha_andes > 0:
            book.income(day, "Assets:Broker:Alpha:Cash:ARS", D(alpha_andes * px(day, "ANDES") * Decimal("0.03")), "ARS",
                        "Income:Dividends", "Dividend ANDES on Alpha", "dividend")
        hdb = book.units.get("Assets:Broker:Beta:HDB30", Decimal(0))
        if m in (1, 7) and hdb > 0:
            book.income(day, "Assets:Broker:Beta:Cash:USD", D(hdb * Decimal("0.0125")), "USD",
                        "Income:Dividends", "Coupon HDB30 on Beta", "dividend")

        # Twice a year part of the money-market fund is redeemed and dollarized at CCL on Gamma.
        if m in (6, 12):
            units = D(book.units["Assets:Broker:Gamma:MMARS"] * Decimal("0.35"), "0.000001")
            nav = px(day, "MMARS")
            book.redeem(day, "Gamma", "MMARS", units, nav, "ARS")
            usd = D(units * nav / mkt.ccl)
            book.fx_to_usd(day, "Gamma", usd, mkt.ccl, "CCL")

        # Occasional disposals and one transfer between brokers.
        if (y, m) in ((2024, 3), (2025, 9)):
            qty = Decimal(int(book.units["Assets:Broker:Alpha:ANDES"] * Decimal("0.3")))
            book.sell(day, "Alpha", "ANDES", qty, px(day, "ANDES"), "ARS")
        if (y, m) == (2025, 4):
            qty = Decimal(int(book.units["Assets:Broker:Beta:HDB30"] / 2))
            book.sell(day, "Beta", "HDB30", qty, px(day, "HDB30"), "USD")
        if (y, m) == (2026, 2):
            qty = Decimal(int(book.units["Assets:Broker:Alpha:GLBX"] * Decimal("0.1")))
            book.sell(day, "Alpha", "GLBX", qty, px(day, "GLBX"), "ARS")
        if (y, m) == (2025, 6):
            book.transfer_first_lot(day + timedelta(days=1), "GLBX", "Alpha", "Beta", "ARS")
        if (y, m) == (2024, 6):
            amount = D(book.units["Assets:Broker:Beta:LEVAR"] * Decimal("0.25"), "1")
            book.parity(day, "Assets:Broker:Beta:LEVAR", -amount, "Equity:Funding:Beta",
                        "Partial withdrawal from leveraged account on Beta", "sell")
            book.funding[("Beta", "ARS")] = book.funding.get(("Beta", "ARS"), Decimal(0)) + amount

    return book


def book_value_usd(book: Book, market: dict[date, Day], d: date, account: str) -> float:
    ticker = account.split(":")[-1]
    units = book.units.get(account, Decimal(0))
    price = market[d].prices[ticker]
    if INSTRUMENT_CURRENCY[ticker] == "USD":
        return float(units * price)
    return float(units * price / market[d].mep)


# ─── Writers ──────────────────────────────────────────────────────────────────

HEADER = "; Synthetic demo data generated by scripts/generate_demo.py. Do not edit by hand.\n"


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def write_ledger(out: Path, book: Book, years: list[int]) -> None:
    main = [HEADER, 'option "title" "Blue Ledger demo portfolio"',
            'option "operating_currency" "ARS"', 'option "operating_currency" "USDMEP"',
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
    return [d for d in market if d.weekday() == 4 or d == END]


def write_prices(out: Path, market: dict[date, Day], years: list[int]) -> None:
    by_year: dict[int, list[str]] = {y: [HEADER] for y in years}
    for d in price_dates(market):
        day = market[d]
        lines = by_year[d.year]
        for commodity, amount, ccy in pricebook.bridge_prices(day.mep, day.ccl, day.real_factor, PARITY):
            lines.append(pricebook.price_line(d.isoformat(), commodity, amount, ccy))
        lines.append(pricebook.price_line(d.isoformat(), "USDBLUE", day.blue, "ARS"))
        for ticker, ccy in INSTRUMENT_CURRENCY.items():
            lines.append(pricebook.price_line(d.isoformat(), ticker, day.prices[ticker], ccy))
    for y, lines in by_year.items():
        write(out / "prices" / f"{y}.beancount", "\n".join(lines) + "\n")


def write_fx_history(out: Path, market: dict[date, Day]) -> None:
    rows = ["date,blue_sell"] + [f"{d},{day.blue}" for d, day in market.items() if is_weekday(d)]
    write(out / "fx_history.csv", "\n".join(rows) + "\n")


def dump_yaml(path: Path, comment: str, data: dict) -> None:
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    write(path, comment + text)


BUCKETS = {
    "buckets": {
        "global_equity": {"label": "Global equity", "type": "equity", "color": "#3b82f6",
                          "accounts": ["Assets:Broker:Alpha:GLBX", "Assets:Broker:Beta:GLBX"]},
        "local_equity": {"label": "Local equity", "type": "equity", "color": "#8b5cf6",
                         "accounts": ["Assets:Broker:Alpha:ANDES"]},
        "sovereign_credit": {"label": "Sovereign credit", "type": "sovereign", "color": "#f59e0b",
                             "accounts": ["Assets:Broker:Beta:HDB30", "Assets:Broker:Beta:TXC27",
                                          "Assets:Broker:Beta:LEVAR"]},
        "peso_cushion": {"label": "Peso cushion", "type": "fund_ars", "color": "#10b981",
                         "accounts": ["Assets:Broker:Gamma:MMARS", "Assets:Broker:Gamma:FixedTerm:ARS"]},
        "usd_ladder": {"label": "USD ladder", "type": "fund_usd", "color": "#06b6d4",
                       "accounts": ["Assets:Broker:Gamma:FUSD", "Assets:Broker:Alpha:FUSD"]},
        "cash": {"label": "Operating cash", "type": "cash", "color": "#94a3b8",
                 "accounts": [a for a, _ in ASSET_ACCOUNTS if ":Cash:" in a]},
    },
    "display": {
        "commodities": {
            "GLBX": {"label": "Global index CEDEAR", "color": "#3b82f6"},
            "ANDES": {"label": "Local equity", "color": "#8b5cf6"},
            "HDB30": {"label": "Hard-dollar bond", "color": "#f59e0b"},
            "TXC27": {"label": "CER-linked bond", "color": "#f97316"},
            "LEVAR": {"label": "Leveraged account", "color": "#ef4444"},
            "MMARS": {"label": "Peso money market", "color": "#10b981"},
            "FUSD": {"label": "Dollar fund", "color": "#06b6d4"},
        },
    },
}

PLAN = {
    "savings_rate_usd_mo": 450,
    "cushion_rule": "peso_cushion_band",
    "rules": [
        {"id": "local_equity_cap", "kind": "max_pct", "bucket": "local_equity", "cap_pct": 6,
         "note": "Single-country equity risk stays small."},
        {"id": "sovereign_range", "kind": "pct_range", "bucket": "sovereign_credit",
         "target_pct_low": 15, "target_pct_high": 20,
         "note": "Direction, not a limit: reduce sovereign exposure over time."},
        {"id": "peso_cushion_band", "kind": "usd_band", "bucket": "peso_cushion",
         "floor_usd": 1000, "cap_usd": 2500, "suspended": False,
         "note": "Enough pesos for a month of expenses; above the cap, convert the excess to dollars."},
    ],
    "targets": {
        "global_equity": {"phase": "grow", "after_milestone": "ladder_complete",
                          "note": "Main growth engine once the USD ladder is complete."},
        "sovereign_credit": {"phase": "reduce", "start_pct": 32, "target_pct_low": 15, "target_pct_high": 20,
                             "note": "Reduce by withdrawing from the leveraged account, not by selling at a loss."},
        "peso_cushion": {"phase": "operational", "rule": "peso_cushion_band",
                         "note": "Sized in dollars at the day's MEP."},
        "local_equity": {"phase": "monitor", "cap_pct": 6, "note": "Only the cap matters."},
    },
    "ladder": [
        {"id": "core", "name": "Core safety", "accounts": ["Assets:Broker:Gamma:FUSD"],
         "target_usd": CORE_TARGET_USD, "note": "Same-day liquidity in dollars. Funded first."},
        {"id": "reserve", "name": "Dollar reserve", "accounts": ["Assets:Broker:Alpha:FUSD"],
         "target_usd": RESERVE_TARGET_USD, "note": "Last line before selling investments."},
        {"id": "peso_buffer", "name": "Peso buffer",
         "accounts": ["Assets:Broker:Gamma:MMARS", "Assets:Broker:Gamma:FixedTerm:ARS"],
         "cap_usd": 2500, "rule": "peso_cushion_band",
         "note": "Operating pesos; refill only with spare pesos, never by selling dollars."},
    ],
    "milestones": [
        {"id": "core_funded", "name": "Core funded", "tiers": ["core"]},
        {"id": "ladder_complete", "name": "USD ladder complete", "tiers": ["core", "reserve"]},
    ],
    "notes": [
        "The ladder is funded in order: core, then reserve. The peso buffer is operational.",
        "Milestone ETAs divide the remaining gap by the monthly savings rate; they are estimates.",
    ],
}

PRICING = {
    "fx": {
        "USDMEP": [{"source": "dolarapi", "casa": "bolsa"}, {"source": "argentinadatos", "casa": "bolsa"}],
        "USDCCL": [{"source": "dolarapi", "casa": "contadoconliqui"},
                   {"source": "argentinadatos", "casa": "contadoconliqui"}],
    },
    "real_lens": {"base_date": str(CER_BASE_DATE), "cer_base": 1.0, "sources": [{"source": "bcra_cer"}]},
    "instruments": {
        "GLBX": [{"source": "data912", "panel": "arg_cedears", "symbol": "GLBX"}],
        "ANDES": [{"source": "data912", "panel": "arg_stocks", "symbol": "ANDES"}],
        "HDB30": [{"source": "data912", "panel": "arg_bonds", "symbol": "HDB30D", "currency": "USD"}],
        "TXC27": [{"source": "data912", "panel": "arg_bonds", "symbol": "TXC27"}],
        "MMARS": [{"source": "cafci", "category": "mercadoDinero", "fund": "Demo Money Market - Clase A"}],
        "FUSD": [{"source": "cafci", "category": "rentaFija", "fund": "Demo Dollar Fund - Clase A", "currency": "USD"}],
    },
    "parity_instruments": PARITY,
}


def write_configs(out: Path) -> None:
    dump_yaml(out / "buckets.yaml",
              "# Bucket membership (accounts in no bucket count as 'unmapped') and UI display.\n" + HEADER.replace(";", "#"),
              BUCKETS)
    dump_yaml(out / "plan.yaml",
              "# Allocation rules, targets, emergency ladder and milestones. See scripts/portfolio.py.\n" + HEADER.replace(";", "#"),
              PLAN)
    dump_yaml(out / "pricing.yaml",
              "# Price sources per commodity for scripts/fetch_prices.py. The demo tickers are fictional,\n"
              "# so live sources do not know them; a real setup lists real symbols and fund names.\n"
              + HEADER.replace(";", "#"),
              PRICING)


def write_derived(out: Path) -> None:
    """Files computed by the engine from the generated ledger: snapshots, contributions, check."""
    os.environ["LEDGER_FILE"] = str(out / "ledger" / "main.beancount")
    os.environ["FX_HISTORY_CSV"] = str(out / "fx_history.csv")
    os.environ["CONTRIBUTIONS_CSV"] = str(out / "contributions.csv")
    os.environ["VALUATION_DATE"] = config.DEMO_END

    from scripts import portfolio, snapshot, sync_contributions
    from scripts.check import net_contributions

    entries, options = portfolio.load_ledger()

    contributions = out / "contributions.csv"
    contributions.unlink(missing_ok=True)
    sync_contributions.sync_contributions()

    log = out / "snapshots" / "portfolio_log.jsonl"
    import json
    lines = []
    for d in sorted({e.date for e in entries if e.__class__.__name__ == "Price"}):
        lines.append(json.dumps(snapshot.make_record(entries, options, d.isoformat())))
    write(log, "\n".join(lines) + "\n")

    summary = portfolio.compute_summary(entries, options, as_of=config.DEMO_END)
    contrib = net_contributions(entries)
    check = {
        "baseline": {
            "date": config.DEMO_END,
            "cost_usd": summary["invested_usd"],
            "value_usd": summary["current_usd"],
            "contributions_usd": round(contrib.get("USD", 0.0), 2),
            "contributions_ars": round(contrib.get("ARS", 0.0), 2),
        },
        "band_pct": 15,
        "plug_max_usd": 300,
        "required_accounts": [a for a, _ in ASSET_ACCOUNTS if ":Cash:" not in a],
        "forbidden_commodities": [],
        "min_contribution_years": 4,
        "max_price_age_business_days": 2,
    }
    dump_yaml(out / "check.yaml", "# Baselines and thresholds for scripts/check.py.\n" + HEADER.replace(";", "#"), check)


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
    write_fx_history(out, market)
    write_configs(out)
    write_derived(out)
    (out / ".gitkeep").unlink(missing_ok=True)
    print(f"[OK] demo written to {out} ({len(book.entries)} transactions, seed {args.seed})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
