"""A tiny synthetic portfolio on the Argentine preset, with amounts that check by hand.

Two price dates; the valuation date is the second one:

    date         MEP    CCL    real factor (constant pesos per peso)
    2026-11-20   1000   1200   0.50
    2026-11-27   1100   1300   0.48

Holdings at the valuation date: 1,000,000 ARS cash, 500 USD cash, 10 STOCK (priced 5,000
ARS), 100 BOND (priced 0.80 USD) and 200,000 LEVAR (parity unit, 1 ARS each).
"""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import yaml

from scripts import config, lenses, pricebook

PRESET = config.REPO_ROOT / "presets" / "argentina" / "lenses.yaml"
VALUATION = "2026-11-27"

MARKET = {
    "2026-11-20": {"mep": "1000", "ccl": "1200", "factor": "0.50", "STOCK": "4500", "BOND": "0.75"},
    "2026-11-27": {"mep": "1100", "ccl": "1300", "factor": "0.48", "STOCK": "5000", "BOND": "0.80"},
}

LEDGER = """option "booking_method" "FIFO"
include "prices.beancount"

2026-11-01 open Assets:Broker:Alpha:Cash:ARS ARS
2026-11-01 open Assets:Broker:Alpha:Cash:USD USD
2026-11-01 open Assets:Broker:Alpha:STOCK STOCK
2026-11-01 open Assets:Broker:Alpha:BOND BOND
2026-11-01 open Assets:Broker:Beta:LEVAR LEVAR
2026-11-01 open Equity:Funding:Alpha
2026-11-01 open Equity:Funding:Beta
2026-11-01 open Income:Contributions

2026-11-02 * "Contribution"
  Assets:Broker:Alpha:Cash:ARS   1000000 ARS
  Income:Contributions

2026-11-02 * "Contribution"
  Assets:Broker:Alpha:Cash:USD   500 USD
  Income:Contributions

2026-11-20 * "Contribution"
  Equity:Funding:Alpha           40000 ARS
  Income:Contributions

2026-11-20 * "Buy STOCK"
  Assets:Broker:Alpha:STOCK      10 STOCK {4000 ARS}
  Equity:Funding:Alpha

2026-11-20 * "Contribution"
  Equity:Funding:Alpha           70 USD
  Income:Contributions

2026-11-20 * "Buy BOND"
  Assets:Broker:Alpha:BOND       100 BOND {0.70 USD}
  Equity:Funding:Alpha

2026-11-20 * "Contribution"
  Equity:Funding:Beta            200000 ARS
  Income:Contributions

2026-11-20 * "Open managed account"
  Assets:Broker:Beta:LEVAR       200000 LEVAR @ 1.00 ARS
  Equity:Funding:Beta
"""

PLAN = {
    "savings_per_month": 500,
    "goals": [
        {"id": "cushion", "name": "Cushion", "amount": 400, "accounts": ["Assets:Broker:Alpha:Cash:USD"]},
        {"id": "reserve", "name": "Reserve", "amount": 2000, "accounts": ["Assets:Broker:Alpha:Cash:ARS"]},
    ],
    "rules": [{"id": "pesos", "kind": "amount_band", "bucket": "pesos", "floor": 100, "cap": 500}],
    "targets": {},
}

BUCKETS = {"buckets": {
    "pesos": {"label": "Pesos", "type": "cash", "accounts": ["Assets:Broker:Alpha:Cash:ARS"]},
    "dollars": {"label": "Dollars", "type": "cash", "accounts": ["Assets:Broker:Alpha:Cash:USD"]},
    "instruments": {"label": "Instruments", "type": "equity", "accounts": [
        "Assets:Broker:Alpha:STOCK", "Assets:Broker:Alpha:BOND", "Assets:Broker:Beta:LEVAR"]},
}}


# Baselines at the valuation date, in MEP dollars: cost is the pesos and dollars paid, value
# the hand computation above.
CHECK = {
    "baseline": {"date": VALUATION, "cost": 1697.27, "value": 1716.36,
                 "contributions": {"ARS": 1_240_000, "USD": 570}},
    "band_pct": 5,
    "plug_max": 100,
    "required_accounts": ["Assets:Broker:Alpha:STOCK", "Assets:Broker:Beta:LEVAR"],
    "min_contribution_years": 1,
    "max_price_age_business_days": 2,
}


def price_text() -> str:
    cfg = lenses.load(PRESET)
    lines = []
    for day, quote in MARKET.items():
        rates = {"USDMEP": Decimal(quote["mep"]), "USDCCL": Decimal(quote["ccl"])}
        for commodity, amount, currency in pricebook.bridge_prices(cfg, rates, Decimal(quote["factor"]), {"LEVAR": "ARS"}):
            lines.append(pricebook.price_line(day, commodity, amount, currency))
        lines.append(pricebook.price_line(day, "STOCK", Decimal(quote["STOCK"]), "ARS"))
        lines.append(pricebook.price_line(day, "BOND", Decimal(quote["BOND"]), "USD"))
    return "\n".join(lines) + "\n"


def build(root: Path) -> dict[str, str]:
    """Write the portfolio under `root` and return the environment that selects it."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "main.beancount").write_text(LEDGER, encoding="utf-8")
    (root / "prices.beancount").write_text(price_text(), encoding="utf-8")
    shutil.copy(PRESET, root / "lenses.yaml")
    (root / "plan.yaml").write_text(yaml.safe_dump(PLAN, sort_keys=False), encoding="utf-8")
    (root / "buckets.yaml").write_text(yaml.safe_dump(BUCKETS, sort_keys=False), encoding="utf-8")
    (root / "check.yaml").write_text(yaml.safe_dump(CHECK, sort_keys=False), encoding="utf-8")
    (root / "fx_history.csv").write_text("date,blue_sell\n2026-11-02,1000\n2026-11-20,1000\n", encoding="utf-8")
    (root / "contributions.csv").write_text("date,cumulative,source\n", encoding="utf-8")
    totals = {lens: 1.0 for lens in ("ARS", "ARS_REAL", "USDMEP", "USDCCL")}
    (root / "log.jsonl").write_text(
        json.dumps({"date": VALUATION, "totals": totals, "source": "pipeline"}) + "\n", encoding="utf-8")
    return {
        "LEDGER_FILE": str(root / "main.beancount"),
        "LENSES_FILE": str(root / "lenses.yaml"),
        "PLAN_FILE": str(root / "plan.yaml"),
        "BUCKETS_FILE": str(root / "buckets.yaml"),
        "CHECK_FILE": str(root / "check.yaml"),
        "FX_HISTORY_CSV": str(root / "fx_history.csv"),
        "CONTRIBUTIONS_CSV": str(root / "contributions.csv"),
        "SNAPSHOT_LOG": str(root / "log.jsonl"),
        "VALUATION_DATE": VALUATION,
    }
