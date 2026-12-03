# Design: configurable currency lenses and savings goals

Status: approved.

## Intent

Blue Ledger reads as a global, multi-currency investment tracker. Its main audience is
people abroad who evaluate the author's work (company representatives, recruiters, CTOs):
they open the live demo, then often the code. Both have to make sense without knowing any
one country's market.

## Goals

- The currencies a portfolio is valued in ("lenses") are declared in configuration. Engine,
  API, scripts and UI work from that declaration.
- The demo is international: US dollars (the planning currency), euros, and dollars of
  January 2023 (adjusted for US inflation).
- Savings goals replace the emergency ladder: a named amount, the accounts that count
  towards it, funded in priority order.
- The Argentine market stays fully supported as a configuration preset.
- Lenses, goals, rules, buckets, targets and the benchmark are editable in the UI, on the
  public demo as well as on a self-hosted install.

## Non-goals

- Editing price sources or instrument definitions in the UI.
- Deadlines or "on track" tracking for goals.
- A live price source for international stocks or funds (demo tickers are fictional).
- Wiring any real books to this engine (roadmap checkpoint B).
- Backward compatibility with the current data formats: only `demo/` consumes them.

## Anti-goals

- An Argentine tracker with new labels: peso- or MEP-specific names in the demo, the UI or
  the core engine mean the work failed.
- Any second path that writes a journal.
- Losing the ability to value an Argentine portfolio.

## Constraints

- The roadmap's locked decisions stand (Python and frontend stack, static hosting, env-var
  data paths, deterministic synthetic demo, validation gate).
- Public repository: synthetic data only; the privacy guard runs before every commit.
- A push to `main` deploys the public demo, so the work lands through one pull request.

## Approaches

| Approach | Trade-off |
|---|---|
| **A. Configurable lenses and goals** (chosen) | Largest change: engine, prices, demo, UI, tests, docs. The code reads as general as the demo looks. |
| B. New demo and labels over the same engine | Small, but the code still says MEP and pesos everywhere, which the audience reads. |
| C. Rewrite for dollars and euros, remove Argentina | Simplest code, but loses a real, tested market integration and the owner's own use case. |

The owner picked A.

## Settings in the UI

| Approach | Trade-off |
|---|---|
| Edit on self-hosted installs only | No server on the demo, but visitors cannot try it. |
| **Edit on the demo too, through a Python function** (chosen) | Visitors see numbers recompute; adds a serverless function before the agent phase. |
| Recompute in the browser | No server, but a second engine in JavaScript that can disagree with the first. |

The owner picked editing on the demo, delivered in the same pull request as the rest.

A Settings tab edits one *settings document*: enabled lenses, planning lens, benchmark,
monthly savings, goals, rules, targets and buckets. Lenses and benchmarks are chosen from
those declared in `lenses.yaml`; sources stay in files.

- `GET /api/settings`: the current document plus the choices (declared lenses, benchmarks,
  asset accounts).
- `POST /api/compute`: validates a document and returns every view computed with it. It
  stores nothing. On the demo this is a Vercel Python function; the browser keeps the
  document and offers "Reset demo".
- `PUT /api/settings`: self-hosted only, enabled by `CONFIG_WRITABLE=1`; writes the YAML
  files atomically.

The compute endpoint is public: it accepts only the settings document, bounds its size and
list lengths, takes no paths or URLs, and reads only the bundled demo.

## Design

### Lenses: `lenses.yaml` (env var `LENSES_FILE`)

```yaml
base: USD                 # currency that rates are quoted in
planning: USD             # lens used by the plan, summaries and rules
timezone: America/New_York
market_calendar: US       # business days for price freshness
lenses:
  - id: USD
    label: US dollars
    symbol: "$"
    kind: base
  - id: EUR
    label: Euros
    symbol: "€"
    kind: rate            # one unit is worth a daily quoted amount of base
    sources: [{source: frankfurter, from: EUR, to: USD}]
  - id: USD_REAL
    label: Dollars of Jan 2023
    symbol: "$"
    kind: real            # base deflated by a price index
    base_date: 2023-01-01
    index_base: 300.0
    sources: [{source: bls_cpi}]
```

The Argentine preset (`presets/argentina/`, configuration only, no data) declares base
`ARS`, the pesos lens, two `rate` lenses (MEP and CCL dollars), a `real` lens on the CER
index, planning lens MEP, and that dollar cash is worth one unit of either dollar lens
(`pegs`).

Price model: every money commodity (lens, peg, parity instrument) has a value in base for
each date; the pipeline writes a direct price from each of them to every lens. Instruments
are priced in their own currency and convert through it. The set of money commodities is
derived from the configuration. A pegged currency takes its value in base from the planning
lens. Price freshness is checked on every `rate` lens against the market calendar.

New price adapters: ECB reference rates (Frankfurter) and US CPI (BLS). CPI is monthly; the
latest published value carries forward. The existing Argentine adapters stay.

### Data formats

- Amount keys carry no currency suffix (`invested`, `current`, `gap`, `floor`, `cap`,
  `savings_per_month`). Amounts are in the planning currency unless keyed by lens.
- Snapshot records: `{"date", "totals": {<lens id>: number}, "source"}`.
- Treemap and history values are keyed by lens id.
- Contributions CSV: `date,cumulative,source`, in base currency.
- Rule kinds: `max_pct`, `pct_range`, `amount_band`.

### Goals

```yaml
savings_per_month: 800
goals:                     # funded in this order
  - id: emergency
    name: Emergency fund
    amount: 6000
    accounts: [Assets:Broker:Gamma:MMUSD]
    note: Six months of expenses, available the same day.
  - id: home
    name: Home deposit
    amount: 25000
    accounts: [Assets:Broker:Alpha:TBILL]
```

A goal reports current value, gap, share filled and, while open, an estimated number of
months: the gaps of this and every earlier goal divided by the monthly savings. Goals
replace `ladder`, `milestones` and `cushion_rule`. An account belongs to at most one goal;
a configuration that lists it twice is rejected. The API serves `/api/goals` instead of
the ladder, milestones and buffer routes. A cash buffer is an ordinary `amount_band` rule.
A target in the `grow` phase may name `after_goal`.

### Benchmark

Declared in `lenses.yaml`, two kinds:

- `inflation`: contributions grown with the real lens's price index. The demo uses it:
  "did the portfolio beat inflation?".
- `cash`: contributions converted on their date into a currency from a rate history file,
  each unit counting as one planning unit; a contribution already made in that currency's
  dollar counts one for one. The Argentine preset uses it for the blue dollar.

### Demo dataset

Same generator contract (seed, fixed range 2023-01-01 to 2026-11-30, byte-reproducible),
brokers Alpha, Beta, Gamma, fictional instruments: a world equity fund, a European equity
fund (priced in euros), a government bond fund, a euro corporate bond, dollar and euro
money-market funds, a term deposit and a leveraged managed account (parity unit). It keeps
every transaction type, including currency exchange between dollars and euros, and shows
one rule in alert, one off target, one goal reached and one in progress.

### UI

Same five tabs and visual design. The lens board, currency symbols, currency toggles and
explanatory copy come from `/api/display`. Goals shows the goal sequence and direction by
bucket. No country-specific wording.

### Scripts and docs

- `four_lens.py` becomes `lens_check.py` with the same assertions stated per lens kind.
- `check.py` uses the planning lens and the configured market calendar.
- README, roadmap (new phase before the scheduled sync, intro and wording), `CLAUDE.md`
  project line and `docs/agent/*.md` describe a global tracker; Argentina appears as the
  preset.

## Done when

- A search of `demo/`, `frontend/src/` and the core engine (outside the Argentine adapters
  and preset) finds no MEP, CCL, ARS, CEDEAR or peso wording; the product name stays.
- Tests run the engine against both the international demo and a small synthetic fixture
  using the Argentine preset, with every holding converting in every lens.
- Test suite, bean-check, health check, lens check, reproducible demo, fresh static export
  and privacy guard all pass in CI.
- Every tab is reviewed in both themes at desktop and mobile widths, with screenshots on
  the pull request.

## Left to the builder

Module layout, exact field names beyond those above, demo tickers and amounts, and how
benchmark histories are stored.
