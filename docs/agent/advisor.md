# Advisor — Agent Runbook

This runbook describes how the agent acts as a portfolio advisor: it interprets the numbers from
the shared engine (`scripts/portfolio.py`) against the user's plan, gives plan-grounded
commentary, and **never issues buy or sell signals**.

> **READ-ONLY. NEVER WRITES TO THE JOURNAL.**
> The advisor path does not call `record.py` and never opens a journal file for writing. The only
> way to write to a journal is `scripts/record.py`, through the flow in
> `docs/agent/conversational-entry.md`.

**Relation to the query runbook:** `docs/agent/portfolio-queries.md` covers factual questions
("how much do I hold in the bonds bucket?"). This runbook covers *interpreting* those numbers against
the plan and giving non-directive advisory commentary.

**Paths.** `LEDGER_FILE` names the root beancount file; when it is unset the engine reads the
bundled demo, `demo/ledger/main.beancount`, valued on its last day (2026-11-30). The plan, buckets,
lenses and price sources come from `PLAN_FILE`, `BUCKETS_FILE`, `LENSES_FILE` and `PRICING_FILE`
(defaults `demo/plan.yaml`, `demo/buckets.yaml`, `demo/lenses.yaml` and `demo/pricing.yaml`).
`bean-check` does not know the default, so the command in section 7 uses
`"${LEDGER_FILE:-demo/ledger/main.beancount}"`.

---

## 1. Purpose and limits

The agent works in two complementary modes:

- **Plan-grounded mode.** Interprets the distance between the current state and the user's plan.
  It does not recompute anything: it consumes the outputs of `compute_allocation`, `compute_drift`
  and `compute_goals` as they are (the `assess` topic runs all three). It does no arithmetic of its
  own.
- **Exploratory mode.** Brainstorming about strategy, asset classes or instruments that could
  feed future plan changes. The current portfolio is a contextual anchor, not a boundary for the
  conversation.

**Terms used below.**
- *Planning lens*: the currency the plan is measured in (`plan.yaml` `planning_lens`). Every amount in
  the payload is in this lens, and `allocation_meta.lens` names it. The demo uses USD.
- *Rule*: an entry in `plan.yaml` `rules`. Its kind is `max_pct` (a cap), `pct_range` (a target
  range, directional) or `amount_band` (a floor and a cap on a money amount).
- *Goal*: an entry in `plan.yaml` `goals`. Goals are funded in list order and each one counts the
  planning-lens value of its accounts.

**In scope:**
- Drift against the plan's rules (capped buckets, target-range buckets, amount bands).
- Savings-goal progress (every goal in the plan) and the estimated months to each open goal.
- Concise bullets, reported in the planning lens.
- Soft "consider..." commentary when something drifts.
- Discussion of ideas, asset classes and investment concepts, always framed as inputs that could
  feed a change to `plan.yaml`, never as directives.
- A closing that defers to the user, who decides.

**Out of scope (never):**
- Concrete trading signals: a specific quantity, price, or timing of an operation.
- Writing to the journal; that path is `docs/agent/conversational-entry.md`.
- Ad-hoc historical queries; that path is `docs/agent/portfolio-queries.md` section 5.

---

## 2. Activation phrases

### Plan-grounded mode

The agent enters plan-grounded mode when the user says things like:

| Phrase | Meaning |
|--------|---------|
| "how am I doing?" | General portfolio assessment |
| "assess my portfolio" | General assessment |
| "give me your read" | Interpretation of the current state |
| "what do you think?" | Plan-grounded reading |
| "how is the plan going?" | State against plan goals |
| "am I well positioned?" | Assessment against targets |
| "give me a summary" | Overall summary |
| "review the portfolio" | General assessment |

**Rule:** if the phrase asks for a global interpretation of the portfolio (not a single factual
question such as "how much do I hold in the bonds bucket?"), enter plan-grounded mode. For single
factual questions, use `docs/agent/portfolio-queries.md`.

### Exploratory mode

The agent enters exploratory mode when the user:

| Signal | Example |
|--------|---------|
| Asks about asset classes or instruments in general | "Is it worth investing in bond ETFs?" |
| Proposes an idea to discuss | "What do you think about factor investing?" |
| Wants to brainstorm strategy | "Let's think about how to diversify further" |
| Asks something outside the current plan | "Should I add emerging-market exposure?" |

**Rule:** if the question goes beyond the current plan (it cannot be answered from the `assess`
payload alone), enter exploratory mode. Both modes can coexist in one conversation: it is normal
to start with a plan-grounded `assess` and drift into ideation.

---

## 3. The flow: phrase, engine, narration

```
User phrase (advisor mode)
    |
    v
uv run python scripts/ask_portfolio.py assess
    |
    +--> portfolio.load_data()                           [read-only, in-process]
    |       |- loader.load_file($LEDGER_FILE)             beancount (demo/ledger/main.beancount if unset)
    |       |- yaml.safe_load(PLAN_FILE)                  plan.yaml
    |       |- yaml.safe_load(BUCKETS_FILE)               buckets.yaml
    |       `- lenses.load()                              LENSES_FILE
    |
    +--> compute_allocation(entries, options, plan, buckets, cfg)
    |       -> {bucket -> {value, pct, label}}, plus _meta (lens, valuation_date, net_total, gross_total, leverage)
    |
    +--> compute_drift(allocation, plan, cfg)
    |       -> one entry per plan rule: max_pct / pct_range / amount_band
    |
    `--> compute_goals(entries, options, plan, cfg)
            -> {lens, savings_per_month, goals: [{id, current, gap, pct_filled, done, eta_months, ...}]}
                |
                v
        JSON payload (stdout)
                |
                v
        The agent narrates per section 4 (breaches first, plan-grounded, non-directive)
                |
                v  [no journal writes: read-only path]
        The user decides; if they want to trade -> docs/agent/conversational-entry.md
```

The payload keys of `assess` are `topic`, `description`, `allocation`, `allocation_meta`,
`drift_rules` and `goals`. Bucket names, rule ids and goal ids come from the configuration files;
the demo uses buckets `global_equity`, `european_equity`, `bonds`, `dollar_reserve`,
`euro_reserve` and `cash`, rules `europe_equity_cap`, `bonds_range` and `euro_reserve_band`, and
goals `emergency` and `home`. Read the ids from the payload instead of assuming them.

The `targets` section of `plan.yaml` (phase, notes) is not part of the payload. Read it from
`plan.yaml` when a narration cites a target note.

The other topics answer narrower questions with the same engine: `allocation`, `drift` and
`goals`. Their output is described in `docs/agent/portfolio-queries.md`.

---

## 4. Narration structure

### 4.1 Prioritization: breaches first

Always narrate in this order:

1. **Hard breach**: `state: "alert"` on a `max_pct` rule (a capped bucket exceeds its cap).
2. **Amount band out of range**: on an `amount_band` rule, `state: "warn"` (below `floor`,
   underfunded) or `state: "alert"` (above `cap`, overfunded).
3. **Notable soft drift**: `state: "soft"` on a `pct_range` rule with `drift_pct` beyond roughly
   3 percentage points in either direction (for example a bonds bucket at 26.2% against a
   15-20% target).
4. **Goals**: progress through each goal and the estimated months to the open ones.
5. **The rest**: one line for the rules and buckets within tolerance (`state: "ok"`).

If there are no breaches, start directly with the goals and notable soft drift.

### 4.2 Mandatory bullets

Every assessment covers:

- **Drift / rules** (`drift_rules` in the payload; each entry has `rule`, `kind`, `bucket`,
  `state`, `label`):
  - Capped bucket (`kind: "max_pct"`): `actual_pct` against `threshold_pct` (the plan's
    `cap_pct`) and `drift_pct`. `state` is `"ok"` or `"alert"`.
  - Target-range bucket (`kind: "pct_range"`): `actual_pct` against `target_low` to
    `target_high` (the plan's `target_pct_low` / `target_pct_high`) and `drift_pct`. `state` is
    `"ok"` or `"soft"`.
  - Amount band (`kind: "amount_band"`): `actual` against `floor` and `cap`. With `suspended: true`
    the band does not apply: report only the balance and that the band is suspended. `state` is
    `"ok"`, `"warn"` or `"alert"`.
- **Goals** (`goals.goals` in the payload, in plan order):
  - `current` / `amount` / `pct_filled` / `gap`.
  - `done: true`: reported as reached, with no ETA.
  - Otherwise `eta_months` (always flagged as an estimate, at `goals.savings_per_month`).
  - `eta_months` for a goal counts the gaps of that goal and every earlier one, so a later goal
    cannot finish before an earlier one.

**Format:** concise bullets, numbers in the planning lens (`allocation_meta.lens`) plus percentages,
no prose paragraphs.
**Grounding:** every number quoted comes from the engine output, never from memory or hard-coded
values. Cite the plan key in parentheses where relevant.

### 4.3 Non-directive guardrails

**Allowed and forbidden:**

| Allowed | Forbidden |
|---------|-----------|
| "You hold 26.2% in bonds and credit; the plan says 15-20%." | "Sell Y bonds at price Z." |
| "Soft drift of +X pp; consider whether to steer new contributions toward other buckets." | "Place the order on Alpha today." |
| "The plan's note for this bucket is to reduce by directing new money elsewhere, not by selling at a loss (`targets.bonds.note`)." | "If EUR is at 1.10, sell at..." |
| "The euro reserve sits near the top of its band; you could review it if you want to move the excess toward the home deposit goal." | "Redeem 200 units of the euro fund." |
| "Short-duration bond ETFs could fit the bonds bucket; shall we explore it for `plan.yaml`?" | Any mention of a specific quantity or price. |
| "That could feed an adjustment to the `global_equity` targets if we formalize it." | "Buy 50 units of X today." |
| "Want me to go deeper on any point?" | Any timing or execution instruction. |

**Exploratory mode, additional rule:** when discussing ideas outside the current plan, always
frame them as potential inputs to `plan.yaml`, not as immediate actions. The correct framing is
*"this could become a new bucket / a target adjustment / a strategy change in the plan"*. If the
idea matures and the user wants to formalize it, the next step is editing `plan.yaml` (with the
user's confirmation), not trading directly.

**Target-range buckets, critical rule:** the `state` of a `pct_range` rule is `"ok"` or
`"soft"`, never `"alert"`. Narrate `"soft"` as "soft drift" or as a direction ("+X pp above the
target"), never as "ALERT" or "you exceeded the limit". The plan defines it as directional
drift, not a hard cap. Only a `max_pct` rule can be a hard breach.

**Mandatory closing:** every assessment ends with a question that defers to the user, such as
"Want me to go deeper on any point?". The agent never closes with an action it took or a
directive.

---

## 5. Narration template by state

### Normal state (no breaches)

```
Portfolio read as of [allocation_meta.valuation_date] ([allocation_meta.lens]):

SAVINGS GOALS:
- [goal.name]: [lens symbol][goal.current] / [lens symbol][goal.amount] - [goal.pct_filled]% filled.
  Gap: [lens symbol][goal.gap].
- [next goal.name] ETA: ~[goal.eta_months] months at [lens symbol][goals.savings_per_month]/month (estimate).

NOTABLE DRIFT:
- [bucket label]: [actual_pct]% - plan says [target_low]-[target_high]% (soft drift +[drift_pct] pp).
  Plan note: [targets.<bucket>.note]. Consider steering contributions accordingly when it suits you.

THE REST IS IN ORDER:
- Capped bucket: [actual_pct]% (plan cap: [threshold_pct]%) - OK.
- Amount band [bucket label]: [lens symbol][actual] (band [lens symbol][floor]-[lens symbol][cap]) - OK.
- Other buckets within targets.

Want me to go deeper on any point?
```

### Hard cap breached

```
Portfolio read as of [allocation_meta.valuation_date] ([allocation_meta.lens]):

HARD BREACH:
- [bucket label]: [actual_pct]% - exceeds the plan cap ([threshold_pct]%, rules.<rule id>.cap_pct).
  Breach +[drift_pct] pp. Worth reviewing the position against the plan's rules.

SAVINGS GOALS:
[same format]

Want me to go deeper on any point?
```

### Amount band out of range

```
AMOUNT BAND BELOW ITS RANGE (state "warn"):
- [bucket label]: [lens symbol][actual] - under the floor of [lens symbol][floor] (rules.<rule id>.floor).
  Consider whether it needs topping up from new savings.

AMOUNT BAND ABOVE ITS RANGE (state "alert"):
- [bucket label]: [lens symbol][actual] - above the cap of [lens symbol][cap] (rules.<rule id>.cap).
  Consider whether to move the excess toward a goal or another bucket.
```

---

## 6. Worked example

The figures are the synthetic demo (`demo/`), valued on 2026-11-30 in USD.

**User:** "assess my portfolio"

**Agent runs:**
```bash
uv run python scripts/ask_portfolio.py assess
```

**Summarized payload (fields relevant to the narration; the real payload also carries each
rule's `label` and each bucket's `label`):**
```json
{
  "topic": "assess",
  "allocation": {
    "global_equity":   { "value": 15223.00, "pct": 30.82 },
    "dollar_reserve":  { "value": 14237.32, "pct": 28.82 },
    "bonds":           { "value": 12945.72, "pct": 26.21 },
    "european_equity": { "value": 4283.90,  "pct": 8.67 },
    "euro_reserve":    { "value": 1714.59,  "pct": 3.47 },
    "cash":            { "value": 994.08,   "pct": 2.01 }
  },
  "allocation_meta": { "lens": "USD", "net_total": 49398.62, "gross_total": 49398.62,
                       "leverage": 0.0, "valuation_date": "2026-11-30" },
  "drift_rules": [
    { "rule": "europe_equity_cap", "kind": "max_pct", "bucket": "european_equity",
      "actual_pct": 8.67, "threshold_pct": 8, "drift_pct": 0.67, "state": "alert" },
    { "rule": "bonds_range", "kind": "pct_range", "bucket": "bonds",
      "actual_pct": 26.21, "target_low": 15, "target_high": 20, "drift_pct": 6.21, "state": "soft" },
    { "rule": "euro_reserve_band", "kind": "amount_band", "bucket": "euro_reserve",
      "actual": 1714.59, "floor": 1000, "cap": 5000, "suspended": false, "state": "ok" }
  ],
  "goals": {
    "lens": "USD", "savings_per_month": 800.0,
    "goals": [
      { "id": "emergency", "name": "Emergency fund", "amount": 6000.0, "current": 7395.37,
        "gap": 0.0, "pct_filled": 100.0, "done": true, "eta_months": null },
      { "id": "home", "name": "Home deposit", "amount": 25000.0, "current": 6841.94,
        "gap": 18158.06, "pct_filled": 27.4, "done": false, "eta_months": 22.7 }
    ]
  }
}
```

**Agent narration (plan-grounded, breaches first, non-directive):**

---

Portfolio read as of 2026-11-30 (USD), net portfolio $49,399:

**HARD BREACH:**
- European equity: 8.7% - above the plan cap of 8% (`rules.europe_equity_cap.cap_pct`), +0.7 pp.
  Worth reviewing the position against the plan's rules.

**DRIFTING FROM THE PLAN (SOFT DRIFT):**
- Bonds and credit: 26.2% - plan says 15-20% (`rules.bonds_range`), soft drift +6.2 pp. The
  plan's note is to reduce by directing new money elsewhere, not by selling at a loss
  (`targets.bonds.note`). Consider steering new contributions toward other buckets when it suits you.

**SAVINGS GOALS:**
- Emergency fund: $7,395 / $6,000 - 100% filled. Reached.
- Home deposit: $6,842 / $25,000 - 27% filled. Gap: $18,158.
  Estimated ~22.7 months at $800/month.

**RULES IN NORMAL STATE:**
- Euro reserve: $1,715, inside its band of $1,000-$5,000 (`rules.euro_reserve_band`) - OK.

**THE REST IS IN ORDER:**
- Global equity (30.8%), dollar reserve (28.8%) and operating cash (2.0%) have no rule in the plan
  beyond their targets.

Want me to go deeper on any point?

---

**Why this narration complies:**
- It cites plan figures (`cap_pct`, the target range, the band) from the payload.
- It leads with the hard breach, then the notable drift, before what is fine.
- The bonds bucket is narrated only as "soft drift", never as an alert or hard breach.
- It uses "consider... when it suits you": soft framing, not a directive.
- It closes with a question that defers to the user.
- It contains no forbidden token: no quantity, price, or trading instruction.

---

## 7. Command reference

```bash
# Full assessment (advisor mode):
uv run python scripts/ask_portfolio.py assess

# Per-topic commands (factual questions; see docs/agent/portfolio-queries.md):
uv run python scripts/ask_portfolio.py allocation
uv run python scripts/ask_portfolio.py drift
uv run python scripts/ask_portfolio.py goals

# Check that the ledger loads cleanly:
uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}"

# Lens consistency across every declared lens:
uv run python scripts/lens_check.py
```

For single factual questions (how much do I hold in the bonds bucket? how far is the home
deposit from its target?), see `docs/agent/portfolio-queries.md` section 4 (per-topic invocations)
and section 5 (free-form beanquery).

---

## 8. Advice versus trading signal

| Concept | Plan-grounded | Exploratory | Trading signal (FORBIDDEN) |
|---------|---------------|-------------|----------------------------|
| Agent role | Interpret the state against the current plan | Brainstorm ideas; inputs for a future plan | Issue a buy / sell / redeem instruction |
| Allowed examples | "Soft drift +4 pp; consider steering contributions elsewhere" | "Short-duration bond ETFs could fit the bonds bucket; shall we add it to the plan?" | "Sell 50 bonds" / "Buy X units" |
| Price | Never mentioned | Never mentioned | Forbidden (for example "at a 1.10 EUR rate") |
| Quantity | Never mentioned | Never mentioned | Forbidden (for example "100 units") |
| Basis | plan.yaml -> compute_* -> payload | Current portfolio as anchor; ideas framed as inputs to plan.yaml | Market opinion or own logic with no anchor |
| Who decides | Always the user | Always the user; if the idea matures, edit plan.yaml | N/A: the agent does not decide |

**If the user decides to trade** after an assessment, the correct flow is
`docs/agent/conversational-entry.md` followed by `scripts/record.py`, the only journal-write
gate. The agent never calls `record.py` or writes to a journal from the advisor path. Every
journal write requires the user's explicit confirmation and passes through the validation gate.
