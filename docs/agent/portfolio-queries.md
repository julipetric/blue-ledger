# Portfolio Queries — Agent Runbook

This runbook describes how the agent answers questions about the portfolio, using the shared
engine (`scripts/portfolio.py`) through the helper `scripts/ask_portfolio.py`, and ad-hoc
beanquery for free-form questions.

Covered: allocation by bucket, drift against plan rules, savings-goal progress and estimated
time to each goal, and value per lens. Free-form beanquery covers everything else in the journal,
such as realized gains by instrument or commissions paid.

**Paths.** `LEDGER_FILE` names the root beancount file; when it is unset the engine reads the
bundled demo, `demo/ledger/main.beancount`, valued on its last day (2026-11-30). `bean-check`
and `bean-query` do not know that default, so the commands below use
`"${LEDGER_FILE:-demo/ledger/main.beancount}"`. The plan, bucket definitions, lenses and price
sources come from `PLAN_FILE`, `BUCKETS_FILE`, `LENSES_FILE` and `PRICING_FILE` (defaults
`demo/plan.yaml`, `demo/buckets.yaml`, `demo/lenses.yaml` and `demo/pricing.yaml`).

> **READ-ONLY. NEVER WRITES TO THE JOURNAL.**
> The Q&A path is strictly read-only. The only way to record transactions is
> `scripts/record.py`, as described in `docs/agent/conversational-entry.md`. This runbook is not
> a substitute for that one.

**Consistency guarantee:** the number the agent returns is the number the dashboard shows,
because both call the same `compute_*` functions in `scripts/portfolio.py`. There is a single
computation path. The agent never hand-computes a portfolio figure.

---

## 1. The flow: question, engine, answer

```
User question
    |
    +--> Classify the pattern -> query type (section 2)
    |
    +--> Is it in the reliable scope? (allocation / drift / goals / assess)
    |       `-> YES -> uv run python scripts/ask_portfolio.py <topic>
    |               |    -> the helper calls compute_* in portfolio.py
    |               `-> ANSWER: JSON with the exact number (same as the dashboard)
    |
    `--> Free-form question? (when did I buy X? how much did I pay in commissions?)
            `-> ad-hoc beanquery (best effort, section 5)
                    -> uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" "<SQL>"
                    `-> ANSWER: table or number (no format guarantee)
```

The agent never calls `record.py` in this flow. The ledger is loaded read-only
(`loader.load_file`); nothing on the Q&A path writes.

---

## 2. Question classification

Topics accepted by the helper: `allocation | drift | goals | assess`.

| Question pattern | Type | Engine function | Scope |
|------------------|------|-----------------|-------|
| "What % do I hold in the bonds bucket?" / "How is the portfolio split?" | Allocation by bucket | `compute_allocation` | reliable |
| "How far am I from the plan?" / "Am I within the ranges?" | Drift vs plan rules | `compute_drift` | reliable |
| "Am I over the cap on a capped bucket?" | Drift: `max_pct` rule | `compute_drift` | reliable |
| "Is the euro reserve within its band?" / "Is it short?" | Drift: `amount_band` rule | `compute_drift` | reliable |
| "How is the home deposit doing?" / "How much is left for the emergency fund?" | Savings goals | `compute_goals` | reliable |
| "When do I reach the home deposit?" | Goal ETA (an estimate) | `compute_goals` | reliable |
| "Give me an overall read of the portfolio" | Plan-grounded assessment | all of the above (`assess`) | reliable; see `docs/agent/advisor.md` |
| "What is the portfolio worth in euros?" | Value per lens | `compute_allocation` / `compute_lens_totals` | reliable for the planning lens; other lenses via free-form beanquery |
| "When did I buy X?" / "How much did I pay in commissions?" / "What transactions happened this month?" | Free-form journal query | ad-hoc beanquery | best effort |

**Rule:** if a question can be answered with a `compute_*` function, use it. Otherwise fall back
to free-form beanquery (section 5).

Per-broker totals are not an engine topic: use free-form beanquery (section 5).

Plan concepts: **buckets** are defined in `buckets.yaml` (which accounts belong to which
bucket). In `plan.yaml`, **rules** have one of three kinds: `max_pct` (a cap on a bucket's share),
`pct_range` (a target range for a share, directional) and `amount_band` (a floor and a cap on a
bucket's value). **Goals** are named amounts funded in list order, each counting the accounts
listed for it. The **planning lens** is the currency the plan is measured in. Rule, bucket and
goal ids are whatever the plan declares; read them from the output rather than assuming them.

---

## 3. Slots by type

Reliable-scope queries need no extra input: the data comes from the ledger and the plan, and
the helper takes only the topic name.

| Type | Slots |
|------|-------|
| Allocation, drift, goals, assess | none |
| Free-form | the question as valid beanquery SQL |

The goal ETA is always an **estimate**: the gaps of the goal and every earlier goal, divided by
`savings_per_month` from `plan.yaml`. To test another rate, change that key in the plan (with the
user's confirmation); the helper has no rate option.

---

## 4. Copy-paste invocations

The JSON below is real output on the bundled demo (numbers rounded for display; `description`
and `label` texts are omitted from some examples). Bucket names come from `buckets.yaml` and
thresholds from `plan.yaml`. Amounts are in the planning lens named in `_meta.lens` or `lens`.

### 4.1 Allocation: "what % do I hold in the bonds bucket?"

```bash
uv run python scripts/ask_portfolio.py allocation
```

```json
{
  "topic": "allocation",
  "buckets": {
    "global_equity":   { "label": "Global equity",       "value": 15223.00, "pct": 30.82 },
    "dollar_reserve":  { "label": "Dollar reserve",      "value": 14237.32, "pct": 28.82 },
    "bonds":           { "label": "Bonds and credit",    "value": 12945.72, "pct": 26.21 },
    "european_equity": { "label": "European equity",     "value": 4283.90,  "pct": 8.67 },
    "euro_reserve":    { "label": "Euro reserve",        "value": 1714.59,  "pct": 3.47 },
    "cash":            { "label": "Operating cash",      "value": 994.08,   "pct": 2.01 }
  },
  "_meta": {
    "lens": "USD",
    "net_total": 49398.62,
    "gross_total": 49398.62,
    "leverage": 0.0,
    "valuation_date": "2026-11-30"
  }
}
```

Answer from `buckets.<bucket>.pct` (share of the net portfolio) or `buckets.<bucket>.value`
(amount in `_meta.lens`).

### 4.2 Drift: "am I over a cap?" / "how far am I from the plan?"

```bash
uv run python scripts/ask_portfolio.py drift
```

```json
{
  "topic": "drift",
  "rules": [
    { "rule": "europe_equity_cap", "kind": "max_pct", "bucket": "european_equity",
      "actual_pct": 8.67, "threshold_pct": 8, "drift_pct": 0.67, "state": "alert",
      "label": "European equity: 8.7% (cap 8%)" },
    { "rule": "bonds_range", "kind": "pct_range", "bucket": "bonds",
      "actual_pct": 26.21, "target_low": 15, "target_high": 20, "drift_pct": 6.21, "state": "soft",
      "label": "Bonds and credit: 26.2% (target 15-20%)" },
    { "rule": "euro_reserve_band", "kind": "amount_band", "bucket": "euro_reserve",
      "actual": 1714.59, "floor": 1000, "cap": 5000, "suspended": false, "state": "ok",
      "label": "Euro reserve: $1,715 (band $1,000-$5,000)" }
  ]
}
```

Three rule kinds, each with its own fields and states:

| `kind` | Fields | States |
|--------|--------|--------|
| `max_pct` | `actual_pct`, `threshold_pct`, `drift_pct` | `ok`, `alert` (above the cap) |
| `pct_range` | `actual_pct`, `target_low`, `target_high`, `drift_pct` | `ok` (inside the range), `soft` (outside it) |
| `amount_band` | `actual`, `floor`, `cap`, `suspended` | `ok`, `warn` (below the floor), `alert` (above the cap); always `ok` while `suspended` is `true` |

A `pct_range` rule never reaches `"alert"`: it expresses direction toward a target range, not a
hard limit. Its `drift_pct` is the distance to the nearest edge of the range (positive above,
negative below, `0` inside).

An `amount_band` rule reads the bucket's value in the planning lens. `floor` and `cap` are in the
same lens and carry the lens symbol in `label`.

### 4.3 Goals: "how is the home deposit doing?" / "when do I reach it?"

```bash
uv run python scripts/ask_portfolio.py goals
```

```json
{
  "topic": "goals",
  "lens": "USD",
  "savings_per_month": 800.0,
  "goals": [
    { "id": "emergency", "name": "Emergency fund", "amount": 6000.0, "current": 7395.37,
      "gap": 0.0, "pct_filled": 100.0, "done": true, "eta_months": null,
      "accounts": ["Assets:Broker:Gamma:MMUSD"], "note": "Same-day money. Funded first." },
    { "id": "home", "name": "Home deposit", "amount": 25000.0, "current": 6841.94,
      "gap": 18158.06, "pct_filled": 27.4, "done": false, "eta_months": 22.7,
      "accounts": ["Assets:Broker:Alpha:MMUSD", "Assets:Broker:Gamma:FixedTerm:USD"],
      "note": "Held in money markets and term deposits until it is spent." }
  ],
  "note": "Months are estimates from the monthly savings rate, not dates."
}
```

Goals are listed in plan order, which is also the funding order. `current` is the planning-lens
value of the goal's accounts; `gap` is `amount` minus `current`, never below zero.

> **An estimate, not a date.** `eta_months` is the time until the goal is funded if all savings
> go to the goals in order, at `savings_per_month`. It is `null` when the goal is `done` or when
> `savings_per_month` is zero.

### 4.4 Value per lens: "what is the portfolio worth in euros?"

The engine values every holding in every lens declared in `LENSES_FILE`, and
`scripts/lens_check.py` prints that table:

```bash
uv run python scripts/lens_check.py
```

The helper answers in the planning lens only. For another declared lens, use the free-form query
in section 5 with `CONVERT(..., 'EUR', <date>)`, or read the dashboard's lens board.

---

## 5. Free-form queries: ad-hoc beanquery (best effort)

For questions outside the reliable scope (section 2), use beanquery directly. This path is
**best effort**: the agent translates the question to beanquery SQL and answers with what the
ledger returns.

```bash
# Current position per account:
uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" \
  "SELECT account, SUM(position) WHERE account ~ '^Assets' GROUP BY account"

# Transactions in a given month:
uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" \
  "SELECT date, narration, account, position WHERE date >= 2026-03-01 AND date <= 2026-03-31"

# Commissions paid:
uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" \
  "SELECT account, SUM(position) WHERE account ~ '^Expenses:Commissions' GROUP BY account"

# Realized P/L (capital gains):
uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" \
  "SELECT account, SUM(position) WHERE account ~ '^Income:Capital-Gains' GROUP BY account"
```

**Limitation:** beanquery answers in each instrument's own currency (USD or EUR, or any other
currency the ledger uses). To compare in a single lens, prefer `compute_allocation`, which already
converts.

---

## 6. Command quick reference

```bash
# Allocation by bucket:
uv run python scripts/ask_portfolio.py allocation

# Drift vs plan rules (caps, target ranges, amount bands):
uv run python scripts/ask_portfolio.py drift

# Savings goals: progress and estimated months:
uv run python scripts/ask_portfolio.py goals

# Plan-grounded assessment payload (see docs/agent/advisor.md):
uv run python scripts/ask_portfolio.py assess

# Value in every declared lens, with consistency assertions:
uv run python scripts/lens_check.py

# Free-form ad-hoc query:
uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" "<SQL>"

# Check that the ledger loads cleanly:
uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}"
```

---

## 7. Reading versus recording

| Action | Runbook | Tool |
|--------|---------|------|
| Answer a question about the portfolio | **This runbook** | `scripts/ask_portfolio.py` (read-only) |
| Interpret the portfolio against the plan | `docs/agent/advisor.md` | `scripts/ask_portfolio.py assess` (read-only) |
| Record a buy, sell, transfer, fund operation, FX, dividend or yield | `docs/agent/conversational-entry.md` | `scripts/record.py` (journal-write gate) |

The agent never calls `record.py` and never writes to any journal file while answering
questions. Every journal write follows the flow in `conversational-entry.md`.
