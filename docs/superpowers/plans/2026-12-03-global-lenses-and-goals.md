# Configurable Lenses, Savings Goals and Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Blue Ledger values a portfolio in currency lenses declared in configuration, tracks savings goals, and lets the configuration be edited in the UI, with an international demo and an Argentine preset.

**Architecture:** `lenses.yaml` declares currencies and benchmarks; `plan.yaml` and `buckets.yaml` hold the user's choices. `scripts/views.py` builds every view from (ledger, plan, buckets, lens config), and the API, the static export and `POST /api/compute` all call it.

**Tech Stack:** Python ≥ 3.12 (uv), beancount 3, beanquery, FastAPI, SvelteKit 2 + Svelte 5, ECharts, Vercel static + one Python function.

**Spec:** `docs/superpowers/specs/2026-12-03-global-lenses-and-goals-design.md`

## Global Constraints

- Public repository: synthetic data only; run `uv run python scripts/privacy_guard.py` before every commit.
- English everywhere in the repo. Comments describe the code as it is and why.
- Every journal write goes through `scripts/record.py`.
- Demo: seed 42, 2023-01-01 to 2026-11-30, byte-reproducible; brokers Alpha, Beta, Gamma; fictional instruments.
- Demo lenses enabled: US dollars (planning), euros, dollars of January 2023. British pounds declared, not enabled.
- Amount keys carry no currency suffix. Contributions CSV: `date,cumulative,source` in base currency. Snapshot record: `{"date", "totals": {lens: number}, "source"}`.
- Rule kinds: `max_pct`, `pct_range`, `amount_band`.
- The Argentine preset keeps lens ids `ARS`, `ARS_REAL`, `USDMEP`, `USDCCL`, so journals and price files written with them load unchanged.
- Work happens on branch `global-lenses`; a push to `main` deploys production.

## Review Focus

- A settings document naming an unknown account, or a rule or target naming a removed bucket: rejected with a message naming it (Task 5).
- An enabled lens with no price on or before the valuation date: error naming the lens, never a silently smaller total (Task 3).
- Planning lens switched to a rate or real lens: goals, rules, summary and benchmark are all in that lens (Task 3).
- `savings_per_month: 0`: open goals report `eta_months: null`; a goal amount ≤ 0 is rejected (Tasks 3, 5).
- A browser holding a settings document the server now rejects: the UI shows the demo, says why, and offers "Reset demo" (Task 8).

---

### Task 1: Lens configuration

**Files:** Create `scripts/lenses.py`, `presets/argentina/lenses.yaml`, `tests/test_lenses.py`. Modify `scripts/config.py` (`lenses_file()`, env `LENSES_FILE`, default `demo/lenses.yaml`; `config_writable()` from `CONFIG_WRITABLE=1`), `tests/conftest.py` (`DATA_ENV_VARS`).

**Produces:**

```python
@dataclass(frozen=True)
class Lens: id: str; label: str; symbol: str; kind: str  # base | rate | real
            note: str; sources: tuple; base_date: str | None; index_base: float | None
@dataclass(frozen=True)
class Benchmark: id: str; kind: str  # inflation | cash
                 label: str; currency: str | None; column: str | None
@dataclass(frozen=True)
class LensConfig: base: str; planning: str; timezone: str; market_calendar: str
                  lenses: tuple[Lens, ...]; pegs: dict[str, tuple[str, ...]]
                  extra_money: tuple[str, ...]; benchmarks: tuple[Benchmark, ...]
    ids: tuple[str, ...]                    # property
    money_commodities: frozenset[str]       # base, lens ids, peg keys, extra_money
    def lens(self, lens_id: str) -> Lens    # RuntimeError naming the id
    def of_kind(self, kind: str) -> tuple[Lens, ...]
def parse(data: dict) -> LensConfig         # RuntimeError on invalid input
def load(path: Path | None = None) -> LensConfig
```

Preset: base `ARS`, planning `USDMEP`, timezone `America/Argentina/Buenos_Aires`, calendar `AR`, `pegs: {USD: [USDMEP, USDCCL]}`, `extra_money: [USDBLUE]`, MEP/CCL sources as in today's `demo/pricing.yaml`, `ARS_REAL` with `base_date: 2023-01-02`, `index_base: 1.0`, source `bcra_cer`, benchmarks `inflation` and `blue` (`kind: cash`, `currency: USD`, `column: blue_sell`).

- [ ] Tests: preset parses; `money_commodities == {"ARS","ARS_REAL","USDMEP","USDCCL","USD","USDBLUE"}`; each of these raises `RuntimeError`: base not a `kind: base` lens, two base lenses, planning not declared, two `real` lenses, `real` without `base_date`/`index_base`, lens id not matching `[A-Z][A-Z0-9_]{1,23}`, peg target not a lens, unknown kind.
- [ ] Implement; `uv run pytest tests/test_lenses.py -q` passes; commit `feat(engine): declare currency lenses in lenses.yaml`.

### Task 2: Price model and pipeline

**Files:** Modify `scripts/pricebook.py`, `scripts/fetch_prices.py`, `scripts/snapshot.py` (`market_today()` uses `cfg.timezone`). Tests: `tests/test_pricebook.py`, `tests/test_fetch_prices.py`.

**Consumes:** `LensConfig`.

**Produces:**

```python
def bridge_prices(cfg: LensConfig, rates: dict[str, Decimal], real_factor: Decimal | None,
                  parity: dict[str, str] | None = None) -> list[tuple[str, Decimal, str]]
def business_days_since(price_date: date, today: date, calendar: str) -> int
def is_stale(last_price_date: date, today: date, calendar: str, threshold: int = 2) -> bool
def src_frankfurter(cfg) -> tuple[Decimal, str]   # {source, from, to}; currency = cfg["to"]
def src_bls_cpi(cfg) -> tuple[Decimal, str]       # latest monthly CUUR0000SA0; currency "CPI"
def run_all(date_str: str, cfg: LensConfig, pricing: dict) -> int
```

`rates` is the value in base of each `rate` lens. `real_factor` = `index_base / index`, real-lens units per base unit. Emission order of the first leg: rate lenses, peg currencies, base, parity units; targets are the lenses; a pair is emitted once in either direction; a pegged pair is exactly `1.00`; a peg's value in base is that of `cfg.planning` (or its first target). Amounts keep at least 2 and at most 8 decimals. The real lens only appears as a target.

- [ ] Tests with the preset, `rates={USDMEP: 1000, USDCCL: 1100}`, factor `0.5`, parity `{"LEVAR": "ARS", "FEEU": "USD"}`: edges include `USDMEP→ARS 1000`, `USD→USDMEP 1`, `USD→USDCCL 1`, `USD→ARS 1000`, `USD→ARS_REAL 500`, `ARS→ARS_REAL 0.5`, `LEVAR→ARS 1`, `LEVAR→USDMEP 0.001`, `LEVAR→ARS_REAL 0.5`, `FEEU→USDCCL 1`, `FEEU→ARS 1000`; no unordered pair twice; parity unit currency outside `money_commodities` raises `ValueError`.
- [ ] Tests with a USD-base config (EUR 1.10, GBP 1.25, factor 0.9): `EUR→USD 1.10`, `USD→USD_REAL 0.9`, `EUR→USD_REAL 0.99`, one `EUR/GBP` edge.
- [ ] Tests: `business_days_since` skips 2026-11-26 for `US` and 2026-11-23 for `AR`; adapters parse canned Frankfurter and BLS payloads (BLS skips `M13` and `-` values); `run_all` writes bridge edges for rate lenses and carries a failed one forward as STALE.
- [ ] Implement; tests pass; commit `feat(prices): derive bridge edges and sources from the lens configuration`.

### Task 3: Engine

**Files:** Modify `scripts/portfolio.py`; create `scripts/views.py`; modify `backend/main.py`, `scripts/export_static.py`, `scripts/ask_portfolio.py`. Create `tests/argentina.py` (builder of a synthetic ledger + prices on the preset) and `tests/test_argentina.py`. Rewrite `tests/test_portfolio.py`, `tests/test_plan_logic.py`, `tests/test_api.py`, `tests/test_ask_portfolio.py`.

**Produces:**

```python
planning_lens(plan, cfg) -> str          # plan["planning_lens"] or cfg.planning
enabled_lenses(plan, cfg) -> tuple[str]  # plan["lenses"] or cfg.ids; planning always included
load_data() -> (entries, options, plan, buckets)          # validates the plan
query_account_values(entries, options, lens, as_of=None)
compute_holdings(entries, options, plan, buckets, cfg)    # {by_broker|by_type: {k: {value, accounts}}}
compute_treemap(entries, options, plan, cfg)              # [{name, values:{lens}, children:[{name, account, commodity, units, values}]}]
compute_holdings_history(entries, options, plan, cfg)     # {dates, series:{c:{units:[], values:{lens:[]}}}}
compute_allocation(entries, options, plan, buckets, cfg)  # {b:{value,pct,label}, _meta:{lens, net_total, gross_total, leverage, valuation_date}}
evaluate_rule / compute_drift                             # amount_band: {actual, floor, cap, suspended, state}
compute_goals(entries, options, plan, cfg)                # {lens, savings_per_month, goals:[{id,name,amount,current,gap,pct_filled,done,eta_months,accounts,note}]}
compute_targets_progress(allocation, plan, goals)         # current_value; after_goal
compute_summary(entries, options, lens, as_of=None)       # {lens, invested, current, gain, gain_pct, valuation_date}
compute_lens_totals(entries, options, lens_ids, as_of=None) -> {lens: float}   # RuntimeError naming a lens with an unconvertible holding
compute_display(buckets, plan, cfg)                       # {planning, lenses:[{id,label,symbol,kind,note}], benchmark:{id,kind,label}, buckets, commodities, types, notes}
views.build(name, entries, options, plan, buckets, cfg); views.NAMES; views.build_all(...) -> {name: body}
```

`views.NAMES`: `snapshot, holdings, holdings/treemap, holdings/history, allocation, drift, goals, targets, display, history, benchmark, settings` (`settings` is added in Task 5, `benchmark` in Task 4).

Goal ETA: sum of gaps of this and earlier goals / `savings_per_month`, 1 decimal; `null` when done or savings ≤ 0. An account in two goals raises `RuntimeError` in `load_data`. `ask_portfolio` topics: `allocation, drift, goals, assess`.

- [ ] Tests: goals on a fabricated two-goal plan (first open: gap g1, eta g1/s; second: eta (g1+g2)/s; reached goal eta null and not counted); savings 0 → eta null; duplicate account raises; `planning_lens: EUR` makes summary, allocation `_meta.lens`, goals and drift amounts EUR and equal to a direct EUR query; a lens with no price raises naming it.
- [ ] Tests on the Argentine fixture (ARS cash, USD cash, ARS instrument, USD instrument, ARS parity unit): every account converts in all four lenses; hand-computed totals in `USDMEP` and `ARS_REAL`.
- [ ] Implement; these tests pass; commit with Task 4 once the demo exists.

### Task 4: International demo, contributions, benchmark, health scripts

**Files:** Rewrite `scripts/generate_demo.py`; modify `scripts/sync_contributions.py`, `scripts/snapshot.py`, `scripts/check.py`, `scripts/check.sh`, `scripts/seed_history.py`; rename `scripts/four_lens.py` → `scripts/lens_check.py`; regenerate `demo/` (adds `lenses.yaml`, drops `fx_history.csv`); CI. Tests: `test_benchmark.py`, `test_snapshot.py`, `test_sync_contributions.py`, `test_health_scripts.py`, `test_generate_demo.py`, `test_record_gate.py`.

**Produces:**

```python
compute_benchmark(entries, plan, cfg, log_path=None, history_path=None, contributions_path=None)
    # [{date, portfolio, benchmark, gap}] in the planning lens
read_contribution_events(path) -> [(date, cumulative_base)]
snapshot.make_record(entries, options, cfg, date_str)   # totals for every declared lens
lens_check.main() -> int
```

Benchmarks: `inflation` = Σ delta·f(contribution date)/f(record date) in base, f = base→real price (first price used for earlier dates); `cash` without `column` = cumulative base contributions; `cash` with `column` = Σ delta / history rate, each unit one planning unit. Base amounts convert to the planning lens at the record date. Contributions in another currency convert to base with the history rate of a `cash` benchmark whose `currency` matches, else with that date's price.

Demo: instruments `WRLD` (world equity fund, USD), `EURX` (European equity fund, EUR), `GOVB` (government bond fund, USD), `EUCB` (euro corporate bond, EUR), `MMUSD`, `MMEUR` (money markets), a USD term deposit, `LEVUSD` (parity, USD). Monthly contributions in USD and EUR; FIFO sells, a broker transfer, fund subscriptions and redemptions, USD↔EUR exchange, dividends and coupons, yield. Prices on 2023-01-01, every Friday and 2026-11-30. CPI 300.0 on 2023-01-01. Goals `emergency` 6000 (reached) and `home` 25000 (open), `savings_per_month: 800`; rules: European equity `max_pct` (alert), bonds `pct_range` (soft), cash reserve `amount_band` (ok). Benchmarks `inflation` (default) and `cash`. Price freshness covers every `rate` lens.

- [ ] Tests: benchmark fixtures with hand-computed series for each kind (inflation with f 1.0→0.8 turns 1000 into 1250); contributions CSV in base; lens check and health check pass on demo and Argentine fixture; stale prices fail FRESHNESS; demo regenerates byte for byte; demo shows exactly one `alert`, one `soft`, one reached and one open goal.
- [ ] Implement, regenerate; `uv run pytest -q`, `uv run bean-check demo/ledger/main.beancount`, `sh scripts/check.sh`, `uv run python scripts/lens_check.py` pass; commit `feat!: international demo, savings goals and configurable benchmarks`.

### Task 5: Settings backend and compute function

**Files:** Create `scripts/settings.py`, `backend/compute.py` (FastAPI router), `api/compute.py`, `tests/test_settings.py`. Modify `backend/main.py`, `scripts/views.py`, `vercel.json`, `api/requirements.txt`, `.vercelignore`.

**Produces:**

```python
class SettingsError(ValueError): errors: list[str]
current_document(plan, buckets, cfg) -> dict
    # {lenses, planning_lens, benchmark, savings_per_month, goals, rules, targets, buckets}
choices(entries, cfg) -> {lenses:[{id,label,symbol,kind}], benchmarks:[{id,kind,label}], accounts:[str]}
validate_document(doc, cfg, accounts) -> dict           # normalized copy or SettingsError
apply_document(doc, plan, buckets) -> (plan, buckets)   # keeps notes and display
write_document(doc, plan, buckets) -> None              # atomic writes of PLAN_FILE, BUCKETS_FILE
```

Views `settings` body: `{settings, choices, writable}`. `POST /api/compute` body = document, response `{views: {name: body}}` for every view except `history`; 422 `{detail: [messages]}`; 413 above 64 KiB. `PUT /api/settings`: 403 unless `CONFIG_WRITABLE=1`, else writes and returns the settings view.

Limits: ≤ 20 goals, ≤ 30 rules, ≤ 30 buckets, ≤ 30 targets, ≤ 100 accounts per list, strings ≤ 200, ids `[a-z0-9_]{1,40}`, colors `#rrggbb`, amounts finite and in [0, 1e12], goal amount > 0, percentages in [0, 100], floor ≤ cap, low ≤ high; an account in at most one bucket and one goal; unknown keys rejected.

- [ ] Tests: the current document validates and recomputes to the same views; each limit and reference rule rejects with a message naming the offender (unknown account, rule on a missing bucket, duplicate goal account, amount 0, 21 goals, unknown key, non-dict body, NaN); a changed goal changes `goals`; compute writes no file; PUT is 403 by default and round-trips through temp config files when enabled.
- [ ] Implement; tests pass; export static data; commit `feat(api): editable settings and a compute endpoint`.

### Task 6: Dashboard, holdings, allocation, alerts, goals

**Files:** `frontend/src/lib/{format.js,api.js}`, `components/{LensBoard,RuleScale}.svelte`, `routes/**`; regenerate `frontend/static/data`.

`format.js`: `money(v, lensMeta, digits)`, `signedMoney`, `lensOf(display, id)`; no hardcoded currency. Lens board, lens toggles, columns and copy come from `display.lenses`; the planning lens leads. Dashboard benchmark names `display.benchmark.label`; "Next goal" replaces the milestone. Goals page: goal sequence with progress and estimate, then direction by bucket, then notes. Footer: "Plain-text books kept with beancount, valued in the currencies you choose."

- [ ] Implement; `npm run build` passes; `grep -riE "mep|ccl|\bars\b|cedear|peso" frontend/src` is empty; commit `feat(ui): views driven by the configured lenses and goals`.

### Task 7: Argentine preset and docs

**Files:** `presets/argentina/{pricing.yaml,README.md,plan.example.yaml}`, `README.md`, `CLAUDE.md` (project line), `docs/ROADMAP.md`, `docs/agent/*.md`, `pyproject.toml` description.

- [ ] Write; privacy guard passes; `grep -riE "mep|ccl|cedear|peso" docs/agent` is empty; commit `docs: describe a multi-currency tracker with an Argentine preset`.

### Task 8: Settings tab

**Files:** Create `frontend/src/lib/settings.svelte.js`, `routes/settings/+page.svelte`; modify `api.js`, `+layout.svelte`.

**Produces:** `getJson(name)` returns the recomputed view while a saved document exists (`localStorage["blue-ledger-settings"]`); `applyDocument(doc)`, `resetDocument()`, `settingsState {custom, error}`. Writable server: Apply sends `PUT`. A rejected saved document leaves the static data in place and shows the messages with "Reset demo".

Sections: Currencies (enable, planning), Goals (name, amount, accounts, order, add, remove), Rules (kind-specific fields), Direction (targets), Buckets (label, color, accounts), Benchmark, monthly savings; Apply and Reset demo. A banner marks recomputed views.

- [ ] Implement; with `CONFIG_WRITABLE` unset and uvicorn behind `npm run dev` in live mode, change a goal and see Goals update; reset restores; commit `feat(ui): settings tab`.

### Task 9: Verification and pull request

- [ ] All CI commands pass locally; screenshots of every tab, both themes, desktop and mobile, reviewed.
- [ ] Push `global-lenses`, open the PR, confirm CI green, call `/api/compute` on the preview and exercise Settings there.

### Task 10: Parity check against private books (local, nothing committed)

- [ ] In a directory outside both repositories, express the owner's plan and buckets in the new format on the Argentine preset; convert the contributions CSV and snapshot log headers.
- [ ] Load the same ledger (read-only, load cache disabled) with the legacy engine and the new one; compare totals per lens, cost and gain, bucket shares, rule states, goal values against ladder tiers, and the benchmark series. Report every difference to the owner; confirm the legacy repository's `git status` is unchanged.
