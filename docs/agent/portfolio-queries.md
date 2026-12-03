# Portfolio Queries — Agent Runbook

This runbook describes how the agent answers questions about the portfolio, using the shared
engine (`scripts/portfolio.py`) through the helper `scripts/ask_portfolio.py`, and ad-hoc
beanquery for free-form questions.

Covered: allocation by bucket, drift against plan rules, emergency-ladder progress, peso-cushion
status, savings-milestone ETA, realized P/L by instrument, and value per lens.

**Paths.** `LEDGER_FILE` names the root beancount file; when it is unset the engine reads the
bundled demo, `demo/ledger/main.beancount`, valued on its last day (2026-11-30). `bean-check`
and `bean-query` do not know that default, so the commands below use
`"${LEDGER_FILE:-demo/ledger/main.beancount}"`. The plan and bucket definitions come from
`PLAN_FILE` and `BUCKETS_FILE` (defaults `demo/plan.yaml` and `demo/buckets.yaml`).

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
    +--> Is it in the reliable scope? (allocation / drift / ladder / milestones / buffer / assess)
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

Topics accepted by the helper: `allocation | drift | ladder | milestones | buffer | assess`.

| Question pattern | Type | Engine function | Scope |
|------------------|------|-----------------|-------|
| "What % do I hold in sovereign credit?" / "How is the portfolio split?" | Allocation by bucket | `compute_allocation` | reliable |
| "How far am I from the plan?" / "Am I within the ranges?" | Drift vs plan rules | `compute_drift` | reliable |
| "Am I over the cap on a capped bucket?" | Drift: `max_pct` rule | `compute_drift` | reliable |
| "Is the peso cushion within its band?" / "Is the peso cushion short?" | Peso cushion status | `compute_buffer_status` (topic `buffer`) | reliable |
| "How is the emergency ladder doing?" / "How much is left for the core tier?" | Emergency ladder | `compute_ladder` | reliable |
| "How far is the USD ladder from complete?" / "When do I fill the reserve?" | Milestones + ETA | `compute_milestones` | reliable |
| "Give me an overall read of the portfolio" | Plan-grounded assessment | all of the above (`assess`) | reliable; see `docs/agent/advisor.md` |
| "When did I buy X?" / "How much did I pay in commissions?" / "What transactions happened this month?" | Free-form journal query | ad-hoc beanquery | best effort |

**Rule:** if a question can be answered with a `compute_*` function, use it. Otherwise fall back
to free-form beanquery (section 5).

Per-broker totals are not an engine topic: use free-form beanquery (section 5).

Plan concepts: **buckets** are defined in `buckets.yaml` (which accounts belong to which
bucket); **drift rules** (`max_pct`, `pct_range`, `usd_band`), the **emergency ladder** tiers
(`core`, `reserve`, `peso_buffer` in the demo) and the **milestones** (`core_funded`,
`ladder_complete`) are defined in `plan.yaml`; the **peso cushion** is the ARS-denominated
liquidity bucket (`peso_cushion`), measured in USD MEP against a floor and a cap. Rule, tier and
milestone ids are whatever the plan declares; read them from the output rather than assuming
them.

---

## 3. Slots by type

Reliable-scope queries need no extra input: the data comes from the ledger and the plan, and
the helper takes only the topic name.

| Type | Slots |
|------|-------|
| Allocation, drift, ladder, milestones, buffer, assess | none |
| Free-form | the question as valid beanquery SQL |

The ETA is always an **estimate**: it divides the remaining gap by the monthly savings rate
`savings_rate_usd_mo` from `plan.yaml`. To test another rate, change that key in the plan (with
the user's confirmation); the helper has no rate option.

---

## 4. Copy-paste invocations

The JSON below is real output on the bundled demo (numbers rounded for display; the
`description` and `label` texts and the per-tier `note` are omitted from some examples). Bucket
names come from `buckets.yaml` and thresholds from `plan.yaml`.

### 4.1 Allocation: "what % do I hold in sovereign credit?"

```bash
uv run python scripts/ask_portfolio.py allocation
```

```json
{
  "topic": "allocation",
  "buckets": {
    "local_equity":     { "label": "Local equity",     "usd": 2281.10, "pct": 8.46 },
    "cash":             { "label": "Operating cash",   "usd": 2064.28, "pct": 7.65 },
    "usd_ladder":       { "label": "USD ladder",       "usd": 4187.55, "pct": 15.52 },
    "global_equity":    { "label": "Global equity",    "usd": 8492.87, "pct": 31.48 },
    "sovereign_credit": { "label": "Sovereign credit", "usd": 7719.85, "pct": 28.62 },
    "peso_cushion":     { "label": "Peso cushion",     "usd": 2229.06, "pct": 8.26 }
  },
  "_meta": {
    "net_total_usd": 26974.71,
    "gross_total_usd": 26974.71,
    "leverage_usd": 0.0,
    "valuation_date": "2026-11-30"
  }
}
```

Answer from `buckets.<bucket>.pct`.

### 4.2 Drift: "am I over a cap?" / "how far am I from the plan?"

```bash
uv run python scripts/ask_portfolio.py drift
```

```json
{
  "topic": "drift",
  "rules": [
    { "rule": "local_equity_cap", "kind": "max_pct", "bucket": "local_equity",
      "actual_pct": 8.46, "threshold_pct": 6, "drift_pct": 2.46, "state": "alert",
      "label": "Local equity: 8.5% (cap 6%)" },
    { "rule": "sovereign_range", "kind": "pct_range", "bucket": "sovereign_credit",
      "actual_pct": 28.62, "target_low": 15, "target_high": 20, "drift_pct": 8.62, "state": "soft",
      "label": "Sovereign credit: 28.6% (target 15-20%)" },
    { "rule": "peso_cushion_band", "kind": "usd_band", "bucket": "peso_cushion",
      "actual_usd": 2229.06, "floor_usd": 1000, "cap_usd": 2500, "suspended": false,
      "state": "ok", "label": "Peso cushion: US$2,229 (band US$1,000-US$2,500)" }
  ]
}
```

Three rule kinds, each with its own fields and states:

| `kind` | Fields | States |
|--------|--------|--------|
| `max_pct` | `actual_pct`, `threshold_pct`, `drift_pct` | `ok`, `alert` (above the cap) |
| `pct_range` | `actual_pct`, `target_low`, `target_high`, `drift_pct` | `ok` (inside the range), `soft` (outside it) |
| `usd_band` | `actual_usd`, `floor_usd`, `cap_usd`, `suspended` | `ok`, `warn` (below the floor), `alert` (above the cap); always `ok` while `suspended` is `true` |

A `pct_range` rule never reaches `"alert"`: it expresses direction toward a target range, not a
hard limit. Its `drift_pct` is the distance to the nearest edge of the range (positive above,
negative below, `0` inside).

### 4.3 Ladder: "how is the emergency ladder doing?"

```bash
uv run python scripts/ask_portfolio.py ladder
```

```json
{
  "topic": "ladder",
  "tiers": {
    "core":        { "name": "Core safety",    "kind": "target", "current_usd": 3105.89, "target_usd": 3000.0,
                     "gap_usd": 0.0,     "pct_filled": 100.0, "suspended": false },
    "reserve":     { "name": "Dollar reserve", "kind": "target", "current_usd": 1081.66, "target_usd": 8000.0,
                     "gap_usd": 6918.34, "pct_filled": 13.5,  "suspended": false },
    "peso_buffer": { "name": "Peso buffer",    "kind": "cap",    "current_usd": 2229.06, "target_usd": 2500.0,
                     "gap_usd": 270.94,  "pct_filled": 89.2,  "suspended": false }
  }
}
```

Each tier also carries a `note` string from the plan (omitted above). Tiers are listed in the
order the plan funds them.

- `kind: "target"` tiers (`core`, `reserve`) have a level to reach, held in dollar instruments.
- `kind: "cap"` tiers (`peso_buffer`) are operational pesos valued in USD at the MEP lens;
  `target_usd` is a ceiling, not a goal. When the rule guarding it is suspended, `suspended` is
  `true` and `gap_usd` is `0.0`: report only the balance.

### 4.4 Milestones: "how far is the USD ladder from complete?"

```bash
uv run python scripts/ask_portfolio.py milestones
```

```json
{
  "topic": "milestones",
  "milestones": {
    "core_funded":     { "name": "Core funded", "tiers": ["core"], "gap_usd": 0.0,
                         "eta_months": 0.0, "savings_rate_usd_mo": 450.0,
                         "is_estimate": true, "done": true },
    "ladder_complete": { "name": "USD ladder complete", "tiers": ["core", "reserve"], "gap_usd": 6918.34,
                         "eta_months": 15.4, "savings_rate_usd_mo": 450.0,
                         "is_estimate": true, "done": false }
  },
  "note": "ETAs are estimates from the monthly savings rate, not dates."
}
```

> **An estimate, not a date.** `is_estimate` is always `true`. `eta_months` is `null` when the
> plan's `savings_rate_usd_mo` is zero and the gap is open.

A milestone's `gap_usd` is the sum of the gaps of the tiers it lists; `done` is `true` when that
gap is zero.

### 4.5 Peso cushion: "is the peso cushion where it should be?"

```bash
uv run python scripts/ask_portfolio.py buffer
```

```json
{
  "topic": "buffer",
  "status": "OK",
  "actual_usd": 2229.06,
  "floor_usd": 1000,
  "cap_usd": 2500,
  "suspended": false,
  "bucket": "peso_cushion",
  "label": "Peso cushion: US$2,229 - OK (OK: US$1,000-US$2,500)"
}
```

`status` is `SHORT` below the floor, `OK` inside the band (or while the band is suspended) and
`ALERT` above the cap. It reports the same figure as the cushion's `usd_band` drift rule
(`ok` = `OK`, `warn` = `SHORT`, `alert` = `ALERT`).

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

**Limitation:** beanquery answers in each instrument's own currency (ARS or USD). To compare in a
single lens, prefer `compute_allocation`, which already converts.

---

## 6. Command quick reference

```bash
# Allocation by bucket:
uv run python scripts/ask_portfolio.py allocation

# Drift vs plan rules (caps, target ranges, USD bands):
uv run python scripts/ask_portfolio.py drift

# Emergency ladder tiers:
uv run python scripts/ask_portfolio.py ladder

# Milestones: USD gap plus estimated ETA:
uv run python scripts/ask_portfolio.py milestones

# Peso cushion status (SHORT / OK / ALERT):
uv run python scripts/ask_portfolio.py buffer

# Plan-grounded assessment payload (see docs/agent/advisor.md):
uv run python scripts/ask_portfolio.py assess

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
