# Argentine preset

Configuration for tracking a portfolio of Argentine assets in pesos and in the two market
dollar rates. It contains no data: it declares which lenses exist and where prices come
from, and it ships an example plan. The engine itself is the same one the international
demo in `demo/` runs on.

## What the preset declares

| File | Contents |
|---|---|
| `lenses.yaml` | The currency lenses, the planning lens, the cash peg and the benchmarks. |
| `pricing.yaml` | Example price sources for instruments, with placeholder tickers and fund names. |
| `plan.example.yaml` | An example plan: goals, allocation rules, targets and notes, in dollars at the MEP rate. |

### Lenses

- **ARS** (`base`): nominal pesos at the valuation date. Exchange rates are quoted in pesos.
- **USDMEP** (`rate`, planning lens): dollars at the MEP rate, the rate at which dollars are
  bought through local bonds. The plan, the summaries and the rules are measured here.
- **USDCCL** (`rate`): dollars at the CCL rate, the rate of dollars moved abroad through
  bonds or certificates.
- **ARS_REAL** (`real`): pesos deflated by the CER index, which the BCRA publishes. One unit
  is a peso of 2 January 2023.

Dollar cash is pegged to both dollar rates (`pegs: USD: [USDMEP, USDCCL]`): a dollar held
in cash is worth one MEP dollar and one CCL dollar, so the two rates never disagree about
cash.

### Benchmark

The preset compares the portfolio with what its contributions would have been worth kept as
blue dollars (`benchmarks: blue`, kind `cash`). Each contribution converts on its date at the
blue dollar sell rate, and each resulting dollar counts as one planning unit. The blue
dollar is quoted for this benchmark only (`extra_money: [USDBLUE]`); it is not a holding.

## Using the preset

Point the data variables at this directory and at your own books. Nothing under
`presets/` is read unless a variable names it, and the demo stays the default.

```bash
export LENSES_FILE=presets/argentina/lenses.yaml
export PRICING_FILE=/path/outside/the/repo/pricing.yaml   # copy of pricing.yaml, edited
export PLAN_FILE=/path/outside/the/repo/plan.yaml         # copy of plan.example.yaml, edited
export LEDGER_FILE=/path/outside/the/repo/ledger/main.beancount
```

Copy `pricing.yaml` and `plan.example.yaml` before editing them, and keep the copies outside
the repository. The files that name your holdings, brokers and goals are yours, not part of
the project. See the data-location table in `scripts/config.py` for the remaining variables
(`PRICES_DIR`, `FX_HISTORY_CSV`, `CONTRIBUTIONS_CSV`, `SNAPSHOT_LOG`, `BUCKETS_FILE`, and so
on).

### Blue dollar history

The blue benchmark needs its rate history in `FX_HISTORY_CSV`. Download it once:

```bash
uv run python scripts/seed_history.py --fetch-history blue
```

The command writes the daily sell rate from 2022-01-01 onwards into `FX_HISTORY_CSV`, in the
column the benchmark names (`blue_sell`). Pass `--since YYYY-MM-DD` to start later. Once the
file exists, the benchmark reads it locally; run the command again to refresh the series.

### Prices

Run the daily pipeline with the preset's lenses and your pricing file:

```bash
uv run python scripts/fetch_prices.py
```

The exchange rates and the CER factor come from `lenses.yaml`. Instrument prices come from
`pricing.yaml`: data912 panels for listed securities, CAFCI for fund NAVs, CoinGecko and
CriptoYa for crypto. Every source is public and needs no credentials.
