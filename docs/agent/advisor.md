# Advisor — Agent Runbook

This runbook describes how the agent acts as a portfolio advisor: it interprets the numbers from
the shared engine (`scripts/portfolio.py`) against the user's plan, gives plan-grounded
commentary, and **never issues buy or sell signals**.

> **READ-ONLY. NEVER WRITES TO THE JOURNAL.**
> The advisor path does not call `record.py` and never opens a journal file for writing. The only
> way to write to a journal is `scripts/record.py`, through the flow in
> `docs/agent/conversational-entry.md`.

**Relation to the query runbook:** `docs/agent/portfolio-queries.md` covers factual questions
("how much do I hold in sovereign credit?"). This runbook covers *interpreting* those numbers against
the plan and giving non-directive advisory commentary.

**Paths.** `LEDGER_FILE` names the root beancount file; when it is unset the engine reads the
bundled demo, `demo/ledger/main.beancount`, valued on its last day (2026-11-30). The plan and
buckets come from `PLAN_FILE` and `BUCKETS_FILE` (defaults `demo/plan.yaml` and
`demo/buckets.yaml`). `bean-check` does not know the default, so the command in section 7 uses
`"${LEDGER_FILE:-demo/ledger/main.beancount}"`.

---

## 1. Purpose and limits

The agent works in two complementary modes:

- **Plan-grounded mode.** Interprets the distance between the current state and the user's plan.
  It does not recompute anything: it consumes the outputs of `compute_allocation`,
  `compute_drift`, `compute_ladder` and `compute_milestones` as they are (the `buffer` topic
  adds `compute_buffer_status` for the peso cushion on its own). It does no arithmetic
  of its own.
- **Exploratory mode.** Brainstorming about strategy, asset classes or instruments that could
  feed future plan changes. The current portfolio is a contextual anchor, not a boundary for the
  conversation.

**In scope:**
- Drift against the plan's rules (capped buckets, target-range buckets, the peso cushion band).
- Emergency-ladder progress (every tier in the plan) and milestone ETAs.
- Concise bullets, reported in the USD MEP lens.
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
question such as "how much do I hold in sovereign credit?"), enter plan-grounded mode. For single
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
    |       `- yaml.safe_load(BUCKETS_FILE)               buckets.yaml
    |
    +--> compute_allocation(entries, options, plan, buckets)
    |       -> {bucket -> {usd, pct, label}}, plus _meta
    |
    +--> compute_drift(allocation, plan)
    |       -> one entry per plan rule: max_pct / pct_range / usd_band
    |
    +--> compute_ladder(entries, options, plan)
    |       -> {tier_id -> current / target / gap / pct_filled / kind / suspended}
    |
    `--> compute_milestones(ladder, plan)
            -> {milestone_id -> gap_usd + eta_months (estimate) + done}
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

The payload keys are `topic`, `description`, `allocation`, `allocation_meta`, `drift_rules`,
`ladder` and `milestones`. Rule ids, tier ids and milestone ids come from `plan.yaml`; the demo
uses rules `local_equity_cap`, `sovereign_range` and `peso_cushion_band`, tiers `core`,
`reserve` and `peso_buffer`, and milestones `core_funded` and `ladder_complete`. Read the ids
from the payload instead of assuming them.

---

## 4. Narration structure

### 4.1 Prioritization: breaches first

Always narrate in this order:

1. **Hard breach**: `state: "alert"` on a `max_pct` rule (a capped bucket exceeds its cap).
2. **Peso cushion out of band**: on the `usd_band` rule, `state: "warn"` (below `floor_usd`,
   underfunded) or `state: "alert"` (above `cap_usd`, overfunded).
3. **Notable soft drift**: `state: "soft"` on a `pct_range` rule with `drift_pct` beyond roughly
   3 percentage points in either direction (for example a sovereign bucket at 28.6% against a
   15-20% target).
4. **Ladder**: progress through the tiers and the milestone ETAs.
5. **The rest**: one line for the rules and buckets within tolerance (`state: "ok"`).

If there are no breaches, start directly with the ladder and notable soft drift.

### 4.2 Mandatory bullets

Every assessment covers:

- **Drift / rules** (`drift_rules` in the payload; each entry has `rule`, `kind`, `bucket`,
  `state`, `label`):
  - Capped bucket (`kind: "max_pct"`): `actual_pct` against `threshold_pct` (the plan's
    `cap_pct`) and `drift_pct`.
  - Target-range bucket (`kind: "pct_range"`): `actual_pct` against `target_low` to
    `target_high` (the plan's `target_pct_low` / `target_pct_high`) and `drift_pct`.
  - Peso cushion (`kind: "usd_band"`): `actual_usd` against `floor_usd` and `cap_usd`. With
    `suspended: true` the band does not apply: report only the balance and that the band is
    suspended.
- **Ladder** (`ladder` in the payload, keyed by tier id):
  - `kind: "target"` tiers (`core`, `reserve`): `current_usd` / `target_usd` / `gap_usd` /
    `pct_filled`.
  - `kind: "cap"` tiers (`peso_buffer`): `current_usd` / `target_usd` (a ceiling) / `gap_usd` /
    `pct_filled`. With `suspended: true`, only `current_usd`.
- **Milestones** (`milestones` in the payload, keyed by milestone id): `gap_usd` and
  `eta_months` (always flagged as an estimate, at `savings_rate_usd_mo`). A milestone with
  `done: true` is reported as reached, with no ETA.

**Format:** concise bullets, numbers in USD MEP plus percentages, no prose paragraphs.
**Grounding:** every number quoted comes from the engine output, never from memory or hard-coded
values. Cite the plan key in parentheses where relevant.

### 4.3 Non-directive guardrails

**Allowed and forbidden:**

| Allowed | Forbidden |
|---------|-----------|
| "You hold 28.6% in sovereign credit; the plan says 15-20%." | "Sell Y bonds at price Z." |
| "Soft drift of +X pp; consider whether to steer new contributions toward other buckets." | "Place the order on Alpha today." |
| "The plan's note for this bucket is to reduce by withdrawing from the leveraged account, not by selling at a loss (`targets.sovereign_credit.note`)." | "If MEP is at 1,430, sell at..." |
| "The peso cushion sits near the top of its band; you could review it if you want to free USD for the reserve tier." | "Redeem 200 units of FUSD." |
| "Short-duration bond ETFs could fit your ladder bucket; shall we explore it for `plan.yaml`?" | Any mention of a specific quantity or price. |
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
Portfolio read as of [allocation_meta.valuation_date] (USD MEP):

EMERGENCY LADDER:
- [core.name]: US$[current_usd] / US$[target_usd] - [pct_filled]% filled. Gap: US$[gap_usd].
- [reserve.name]: US$[current_usd] / US$[target_usd] - [pct_filled]% filled. Gap: US$[gap_usd].
  [ladder_complete.name] ETA: ~[eta_months] months at US$[savings_rate_usd_mo]/month (estimate).
- [peso_buffer.name] (peso cushion): US$[current_usd] / US$[target_usd] ceiling - [pct_filled]% filled.

NOTABLE DRIFT:
- [bucket label]: [actual_pct]% - plan says [target_low]-[target_high]% (soft drift +[drift_pct] pp).
  Plan note: [targets.<bucket>.note]. Consider steering contributions accordingly when it suits you.

THE REST IS IN ORDER:
- Capped bucket: [actual_pct]% (plan cap: [threshold_pct]%) - OK.
- Peso cushion: US$[actual_usd] (band US$[floor_usd]-US$[cap_usd]) - OK.
- Other buckets within targets.

Want me to go deeper on any point?
```

### Hard cap breached

```
Portfolio read as of [allocation_meta.valuation_date] (USD MEP):

HARD BREACH:
- [bucket label]: [actual_pct]% - exceeds the plan cap ([threshold_pct]%, rules.<rule id>.cap_pct).
  Breach +[drift_pct] pp. Worth reviewing the position against the plan's rules.

EMERGENCY LADDER:
[same format]

Want me to go deeper on any point?
```

### Peso cushion out of band

```
PESO CUSHION BELOW ITS BAND (state "warn"):
- Peso cushion: US$[actual_usd] - under the floor of US$[floor_usd] (rules.<rule id>.floor_usd).
  Consider whether it needs refilling with spare pesos.

PESO CUSHION ABOVE ITS BAND (state "alert"):
- Peso cushion: US$[actual_usd] - above the cap of US$[cap_usd] (rules.<rule id>.cap_usd).
  Consider whether to move the excess into USD toward the reserve tier.
```

---

## 6. Worked example

The figures are the synthetic demo (`demo/`), valued on 2026-11-30.

**User:** "assess my portfolio"

**Agent runs:**
```bash
uv run python scripts/ask_portfolio.py assess
```

**Summarized payload (fields relevant to the narration; the real payload also carries each
bucket's `label`, each rule's `label` and each tier's `name` and `note`):**
```json
{
  "topic": "assess",
  "allocation": {
    "local_equity":     { "usd": 2281.10, "pct": 8.46 },
    "cash":             { "usd": 2064.28, "pct": 7.65 },
    "usd_ladder":       { "usd": 4187.55, "pct": 15.52 },
    "global_equity":    { "usd": 8492.87, "pct": 31.48 },
    "sovereign_credit": { "usd": 7719.85, "pct": 28.62 },
    "peso_cushion":     { "usd": 2229.06, "pct": 8.26 }
  },
  "allocation_meta": { "net_total_usd": 26974.71, "gross_total_usd": 26974.71,
                       "leverage_usd": 0.0, "valuation_date": "2026-11-30" },
  "drift_rules": [
    { "rule": "local_equity_cap", "kind": "max_pct", "bucket": "local_equity",
      "actual_pct": 8.46, "threshold_pct": 6, "drift_pct": 2.46, "state": "alert" },
    { "rule": "sovereign_range", "kind": "pct_range", "bucket": "sovereign_credit",
      "actual_pct": 28.62, "target_low": 15, "target_high": 20, "drift_pct": 8.62, "state": "soft" },
    { "rule": "peso_cushion_band", "kind": "usd_band", "bucket": "peso_cushion",
      "actual_usd": 2229.06, "floor_usd": 1000, "cap_usd": 2500, "suspended": false, "state": "ok" }
  ],
  "ladder": {
    "core":        { "kind": "target", "current_usd": 3105.89, "target_usd": 3000.0,
                     "gap_usd": 0.0,     "pct_filled": 100.0, "suspended": false },
    "reserve":     { "kind": "target", "current_usd": 1081.66, "target_usd": 8000.0,
                     "gap_usd": 6918.34, "pct_filled": 13.5,  "suspended": false },
    "peso_buffer": { "kind": "cap",    "current_usd": 2229.06, "target_usd": 2500.0,
                     "gap_usd": 270.94,  "pct_filled": 89.2,  "suspended": false }
  },
  "milestones": {
    "core_funded":     { "gap_usd": 0.0,     "eta_months": 0.0,  "savings_rate_usd_mo": 450.0,
                         "is_estimate": true, "done": true },
    "ladder_complete": { "gap_usd": 6918.34, "eta_months": 15.4, "savings_rate_usd_mo": 450.0,
                         "is_estimate": true, "done": false }
  }
}
```

**Agent narration (plan-grounded, breaches first, non-directive):**

---

Portfolio read as of 2026-11-30 (USD MEP), net portfolio US$26,975:

**HARD BREACH:**
- Local equity: 8.5% - above the plan cap of 6% (`rules.local_equity_cap.cap_pct`), +2.5 pp.
  Worth reviewing the position against the plan's rules.

**DRIFTING FROM THE PLAN (SOFT DRIFT):**
- Sovereign credit: 28.6% - plan says 15-20% (`rules.sovereign_range`), soft drift +8.6 pp. The
  plan's note is to reduce by withdrawing from the leveraged account, not by selling at a loss
  (`targets.sovereign_credit.note`). Consider steering new contributions toward other buckets when
  it suits you.

**EMERGENCY LADDER:**
- Core safety: US$3,106 / US$3,000 - 100% filled. Core funded.
- Dollar reserve: US$1,082 / US$8,000 - 14% filled. Gap: US$6,918.
  USD ladder complete ETA: ~15.4 months at US$450/month (estimate).
- Peso buffer: US$2,229 / US$2,500 ceiling - 89% filled.

**RULES IN NORMAL STATE:**
- Peso cushion: US$2,229, inside its band of US$1,000-US$2,500 (`rules.peso_cushion_band`) - OK.

**THE REST IS IN ORDER:**
- Global equity (31.5%), USD ladder (15.5%) and operating cash (7.7%) have no rule in the plan.

Want me to go deeper on any point?

---

**Why this narration complies:**
- It cites plan figures (`cap_pct`, the target range, the band) from the payload.
- It leads with the hard breach, then the notable drift, before what is fine.
- The sovereign bucket is narrated only as "soft drift", never as an alert or hard breach.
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
uv run python scripts/ask_portfolio.py ladder
uv run python scripts/ask_portfolio.py milestones
uv run python scripts/ask_portfolio.py buffer

# Check that the ledger loads cleanly:
uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}"

# Four-lens snapshot:
uv run python scripts/lens_check.py
```

For single factual questions (how much do I hold in sovereign credit? what is the gap in the
reserve tier?), see `docs/agent/portfolio-queries.md` section 4 (per-topic invocations) and
section 5 (free-form beanquery).

---

## 8. Advice versus trading signal

| Concept | Plan-grounded | Exploratory | Trading signal (FORBIDDEN) |
|---------|---------------|-------------|----------------------------|
| Agent role | Interpret the state against the current plan | Brainstorm ideas; inputs for a future plan | Issue a buy / sell / redeem instruction |
| Allowed examples | "Soft drift +4 pp; consider steering contributions elsewhere" | "Short-duration bond ETFs could fit the reserve tier; shall we add it to the plan?" | "Sell 50 bonds" / "Buy X units" |
| Price | Never mentioned | Never mentioned | Forbidden (for example "at a 1,500 MEP") |
| Quantity | Never mentioned | Never mentioned | Forbidden (for example "100 units") |
| Basis | plan.yaml -> compute_* -> payload | Current portfolio as anchor; ideas framed as inputs to plan.yaml | Market opinion or own logic with no anchor |
| Who decides | Always the user | Always the user; if the idea matures, edit plan.yaml | N/A: the agent does not decide |

**If the user decides to trade** after an assessment, the correct flow is
`docs/agent/conversational-entry.md` followed by `scripts/record.py`, the only journal-write
gate. The agent never calls `record.py` or writes to a journal from the advisor path. Every
journal write requires the user's explicit confirmation and passes through the validation gate.
