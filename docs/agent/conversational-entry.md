# Conversational Entry — Agent Runbook

This runbook describes how the agent turns a natural-language statement ("I bought 10 WRLD at
107.08 USD on Alpha") into a balanced beancount entry, validates it against the full ledger, and
appends it to the journal only when validation passes.

Covered transaction types (eight): buy, sell (automatic capital gain), transfer between brokers,
fund subscription, fund redemption, FX conversion, dividend, and yield accrual. New instruments
and new accounts are onboarded through the structural flow in section 6.

All examples use the synthetic demo (`demo/`): brokers Alpha, Beta, Gamma; the planning lens is
USD, with EUR as a second currency. Instruments: WRLD (world equity fund, priced in USD), EURX
(European equity fund, priced in EUR), GOVB (government bond fund, USD), EUCB (euro corporate bond,
EUR), MMUSD (dollar money-market fund), MMEUR (euro money-market fund), LEVUSD (a leveraged managed
account; 1 LEVUSD = 1 USD of net capital, a parity unit), and a fixed-term deposit held in
`Assets:Broker:Gamma:FixedTerm:USD`. Amounts are illustrative.

The agent replies in the user's language. Everything written to files is English.

**Paths.** `LEDGER_FILE` names the root beancount file; when it is unset the engine reads the
bundled demo, `demo/ledger/main.beancount`. Commands below pass `"$LEDGER_FILE"`; `bean-check`
and `bean-query` do not know the default, so with the variable unset use
`"${LEDGER_FILE:-demo/ledger/main.beancount}"`. Beside the root file live the journals
(`<ledger dir>/<year>.beancount`, for example `demo/ledger/2026.beancount`) and the account and
commodity declarations (`<ledger dir>/accounts.beancount`). Prices live in
`PRICES_DIR/<year>.beancount` (default `demo/prices/<year>.beancount`).

---

## 1. The flow: draft, validate, append

```
User statement
    |
    +--> Classify verb -> transaction type (section 2)
    |
    +--> Check required slots; ask ONE clarifying question if anything is missing (section 3)
    |
    +--> New instrument or account? -> propose structural block -> user confirms (section 6)
    |
    +--> Write the draft to pending/draft.beancount
    |
    +--> uv run python scripts/record.py pending/draft.beancount --check-only   (preview)
    |         `- errors -> show them to the user, fix the draft, retry
    |
    `--> uv run python scripts/record.py pending/draft.beancount               (append)
              |- RED (errors)  -> the journal is not modified; the draft stays in place
              |                   so it can be corrected and retried
              `- GREEN (clean) -> appended to the journal; the draft is removed
```

Every journal write goes through this validation gate. Nothing else appends to a journal.

**Invariant per append:** after each append, `uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}"` exits 0.

**Operating modes:**

| Entry kind | Action |
|------------|--------|
| Routine: only already-declared instruments and accounts | validate, then append after the user confirms the previewed entry |
| Structural: new instrument, new account, new price path | show the proposed block, user confirms, validate, append |

The user always sees the previewed entry (the `--check-only` output) and confirms before the real
append.

---

## 2. Verb classification: verb to transaction type

The user may write in any language. The English verbs below are the reference forms.

| Verb / expression | Type |
|-------------------|------|
| bought / buy | Buy |
| sold / sell | Sell |
| transferred / moved (between brokers) | Transfer between brokers |
| subscribed / put money into a fund | Fund subscription |
| redeemed / withdrew from a fund | Fund redemption |
| converted / exchanged | FX conversion |
| received a dividend / coupon | Dividend |
| accrued / yielded / credited interest | Yield accrual |

---

## 3. Required slots and the clarification protocol

### Slots by type

| Type | Required slots |
|------|----------------|
| Buy | instrument, quantity, price, broker, currency (commission optional) |
| Sell | instrument, quantity, price, broker, currency |
| Transfer | instrument, quantity, source broker, destination broker |
| Fund subscription | fund, amount and currency, NAV of the day, broker |
| Fund redemption | fund, units (or approximate amount), NAV of the day, broker |
| FX conversion | amount and currency given, amount and currency received, rate, broker |
| Dividend | instrument, amount received, currency, broker, date |
| Yield accrual | fund or deposit, amount or units credited, NAV of the day (when credited in units), broker |

**Rule:** if exactly one slot is missing or ambiguous, ask ONE clarifying question before
drafting. If several are missing, ask for the most blocking one first. Never guess the broker or
the exchange rate, the price or the NAV.

A commission is optional and never a reason to ask. When the owner gives one, book it on
`Expenses:Commissions`; when it is not mentioned, draft without it and say in one short sentence
that no commission was included, so it can be added. Never invent an amount.

**Example clarifying questions:**
- "Which broker was the purchase on: Alpha, Beta or Gamma?"
- "Was the price in USD or EUR?"

---

## 4. Templates: buys, sells and transfers

Instrument accounts are `Assets:Broker:<Broker>:<Ticker>`. Instrument buys and sells settle
against `Equity:Funding:<Broker>`, which represents the broker's untracked settlement cash. Cash
accounts (`Assets:Broker:<Broker>:Cash:<CCY>`) are used only for FX conversions, fund
subscriptions and redemptions, and dividends and yield.

### 4.1 Buy: "bought <qty> <TICKER> at <price> on <Broker>"

```beancount
2026-11-30 * "Buy <TICKER> on <Broker>" ^buy
  Assets:Broker:<Broker>:<TICKER>   <qty> <TICKER> {<price> <CCY>}
  Expenses:Commissions              <fee> <CCY>                      ; optional, when the broker charges a separate fee
  Equity:Funding:<Broker>                                           ; amount-less: beancount balances it
```

**Example: "bought 10 WRLD at 107.08 USD on Alpha, no separate commission":**

```beancount
2026-11-30 * "Buy WRLD on Alpha" ^buy
  Assets:Broker:Alpha:WRLD          10 WRLD {107.08 USD}
  Equity:Funding:Alpha
```

If WRLD is not declared, run the new-instrument flow (section 6) before drafting.

**With a separate commission:**

```beancount
2026-11-30 * "Buy WRLD on Alpha" ^buy
  Assets:Broker:Alpha:WRLD          10 WRLD {107.08 USD}
  Expenses:Commissions              4.25 USD
  Equity:Funding:Alpha                                              ; amount-less: covers cost plus commission (-1075.05 USD)
```

**Example: "bought 2 EURX at 80.88 EUR on Alpha":**

```beancount
2026-11-30 * "Buy EURX on Alpha" ^buy
  Assets:Broker:Alpha:EURX          2 EURX {80.88 EUR}
  Equity:Funding:Alpha                                              ; balances in EUR
```

### 4.2 Sell with automatic capital gain: "sold <qty> <TICKER> at <price> on <Broker>"

```beancount
2026-11-30 * "Sell <TICKER> on <Broker>" ^sell
  Assets:Broker:<Broker>:<TICKER>  -<qty> <TICKER> {} @ <price> <CCY>   ; {} = FIFO lot selection
  Equity:Funding:<Broker>           <qty*price> <CCY>                    ; proceeds (explicit amount)
  Income:Capital-Gains                                                   ; realized gain/loss (amount-less)
```

**How it works:**
- `{}` tells beancount to select lots FIFO (the booking method configured in the main ledger
  file as `"FIFO"`).
- `@ <price>` is the sale price per unit.
- `Equity:Funding:<Broker>` carries the explicit proceeds (`qty x price`).
- `Income:Capital-Gains` carries **no amount**: beancount computes the realized gain or loss and
  balances the entry. The agent never calculates the gain by hand.

**Date constraint:** beancount cannot FIFO-match a lot acquired on the same day as the sale. If
the purchase and the sale fall on the same day, date the sale on the next day, or confirm that an
earlier lot exists in the same account.

**Example: "sold 4 WRLD at 109.01 USD on Alpha" (the oldest lot, 6 WRLD, cost 105.34 USD):**

```beancount
2026-11-30 * "Sell WRLD on Alpha" ^sell
  Assets:Broker:Alpha:WRLD         -4 WRLD {} @ 109.01 USD
  Equity:Funding:Alpha            436.04 USD                            ; 4 x 109.01
  Income:Capital-Gains                                                  ; beancount computes: 436.04 - (4 x 105.34) = 14.68 USD
```

Beancount books the gain as a negative `Income:Capital-Gains` amount (a gain is negative income).

### 4.3 Transfer between brokers (no capital gain): "moved <qty> <TICKER> from <BrokerA> to <BrokerB>"

```beancount
2026-11-30 * "Transfer <TICKER> <BrokerA> to <BrokerB>" ^transfer
  Assets:Broker:<BrokerA>:<TICKER>  -<qty> <TICKER> {}                                  ; lot leaves at its FIFO cost
  Assets:Broker:<BrokerB>:<TICKER>   <qty> <TICKER> {<same cost> <CCY>, <acquisition date>}
```

**Key rule:** there is no `Income:Capital-Gains` posting. A transfer between brokers is not a
taxable event; the cost basis moves unchanged. The receiving leg carries the original cost and
the original acquisition date (`{cost CCY, YYYY-MM-DD}`), so the lot keeps its place in the FIFO
order and the cost matches the lot that left. Read both values from the lot being moved: query
its `cost_number` and `cost_date` with `bean-query`. The quantity must not exceed that single
lot; move several lots with one transaction per lot.

**Example: "moved 3 WRLD from Alpha to Beta" (oldest Alpha lot: cost 81.83 USD, acquired
2023-01-05):**

```beancount
2026-11-30 * "Transfer WRLD Alpha to Beta" ^transfer
  Assets:Broker:Alpha:WRLD         -3 WRLD {}
  Assets:Broker:Beta:WRLD           3 WRLD {81.83 USD, 2023-01-05}
```

The destination account (`Assets:Broker:Beta:WRLD`) must be declared. If it is not, run the
structural flow (section 6) for the destination account.

---

## 4b. Templates: funds and FX

### 4b.1 Fund subscription: "subscribed <amount> to <fund> on <Broker>"

A fund is a fungible asset held in units with a cost per unit. A subscription buys units: cash
leaves the broker's cash account and fund units arrive. Cash accounts are used here because the
cash genuinely moves.

**Unit derivation:**

```
units = amount / NAV_of_the_day
```

Use **6 decimals**. A fund in a high-denomination currency can have a NAV well above 100 per unit,
while a fund in a low-denomination currency can have a NAV near 1; six decimals preserves precision
for both.

**Spoken name to commodity mapping.** Marketing names differ from official fund names, so the
mapping is explicit. Ask for the exact fund name when the spoken name is ambiguous or absent:

| Spoken name | Commodity | Account |
|-------------|-----------|---------|
| "the dollar money-market fund" on Alpha | MMUSD | `Assets:Broker:Alpha:MMUSD` |
| "the dollar money-market fund" on Gamma | MMUSD | `Assets:Broker:Gamma:MMUSD` |
| "the euro money-market fund" on Gamma | MMEUR | `Assets:Broker:Gamma:MMEUR` |

**Template:**

```beancount
2026-11-30 * "Subscribe <fund> on <Broker>" ^fund-sub
  Assets:Broker:<Broker>:<COMMODITY>   <amount>/<NAV> <COMMODITY> {<NAV> <CCY>}
  Assets:Broker:<Broker>:Cash:<CCY>   -<amount> <CCY>
```

**Example: "subscribed 201.60 USD to MMUSD on Alpha, NAV 1.148689 USD":**

```beancount
2026-11-30 * "Subscribe MMUSD on Alpha" ^fund-sub
  Assets:Broker:Alpha:MMUSD            175.504423 MMUSD {1.148689 USD}
  Assets:Broker:Alpha:Cash:USD        -201.60 USD
```

*Derivation: 201.60 / 1.148689 = 175.504423 units (6 decimals); 175.504423 x 1.148689 = 201.60 USD
within the balancing tolerance.*

**Example: "subscribed 58.56 EUR to MMEUR on Gamma, NAV 1.094620 EUR":**

```beancount
2026-11-30 * "Subscribe MMEUR on Gamma" ^fund-sub
  Assets:Broker:Gamma:MMEUR            53.498018 MMEUR {1.094620 EUR}
  Assets:Broker:Gamma:Cash:EUR        -58.56 EUR
```

### 4b.2 Fund redemption: "redeemed <units or amount> of <fund> on <Broker>"

A redemption is a FIFO sale of fund units: units leave and cash arrives. If the NAV moved since
the subscription, `Income:Capital-Gains` absorbs the difference (amount-less, auto-balanced).

```beancount
2026-11-30 * "Redeem <fund> on <Broker>" ^fund-redeem
  Assets:Broker:<Broker>:<COMMODITY>  -<units> <COMMODITY> {} @ <sale NAV> <CCY>
  Assets:Broker:<Broker>:Cash:<CCY>    <units*sale NAV> <CCY>          ; proceeds (explicit amount)
  Income:Capital-Gains                                                  ; realized gain/loss (amount-less)
```

**How it works:**
- `{}` selects lots FIFO, as in a sell.
- `@ <sale NAV>` is the redemption price per unit.
- The cash account carries the explicit proceeds; `Income:Capital-Gains` carries no amount.
- If the NAV did not change, the gain is 0; if it rose, the gain is booked as negative income.

**Date constraint:** the same-day FIFO rule applies. A subscription and its redemption cannot be
dated the same day.

**Example: "redeemed 50 MMUSD on Alpha at NAV 1.160000 USD" (the oldest lot was subscribed at
1.148689 USD):**

```beancount
2026-11-30 * "Redeem MMUSD on Alpha" ^fund-redeem
  Assets:Broker:Alpha:MMUSD           -50.000000 MMUSD {} @ 1.160000 USD
  Assets:Broker:Alpha:Cash:USD         58.00 USD                       ; 50 x 1.16
  Income:Capital-Gains                                                 ; beancount computes: 58.00 - (50 x 1.148689) = 0.57 USD
```

**Lot selection note:** `{}` always takes the oldest lot first. To redeem a specific lot, state its
cost and acquisition date (`{<subscription NAV> <CCY>, <acquisition date>}`) instead of `{}`.

### 4b.3 FX conversion: "exchanged <amount> <CCY> to <CCY> on <Broker>"

An FX conversion swaps cash: one currency leaves and the other arrives at the stated rate. Cash
accounts are used because the cash genuinely moves.

**The price annotation sits on the leg that is received.** Its rate is the amount of the paid
currency per unit of the received currency. The paid leg is written so that the received amount
times the rate equals it exactly. Without the annotation the entry has two currencies and no price,
and beancount rejects it as unbalanced.

**The rate is never assumed.** Ask for it when the user does not give it. It is the rate the
broker executed at, so the narration records the broker and the currency pair.

**Template, paying USD and receiving EUR:**

```beancount
2026-11-30 * "Exchange USD to EUR on <Broker>" ^fx
  Assets:Broker:<Broker>:Cash:USD   -<received EUR x rate> USD
  Assets:Broker:<Broker>:Cash:EUR    <received EUR> EUR @ <rate> USD
```

**Example: "exchanged 105 USD to EUR on Beta at 1.0500 USD per EUR, received 100.00 EUR":**

```beancount
2026-11-30 * "Exchange USD to EUR on Beta" ^fx
  Assets:Broker:Beta:Cash:USD      -105.00 USD
  Assets:Broker:Beta:Cash:EUR       100.00 EUR @ 1.0500 USD
```

*Derivation: 100.00 x 1.0500 = 105.00 USD. When the user gives the paid amount, divide it by the
rate and round the received amount to cents; then recompute the paid leg as received x rate so the
two legs agree exactly.*

**Template, paying EUR and receiving USD:**

```beancount
2026-11-30 * "Exchange EUR to USD on <Broker>" ^fx
  Assets:Broker:<Broker>:Cash:EUR   -<received USD x rate> EUR
  Assets:Broker:<Broker>:Cash:USD    <received USD> USD @ <rate> EUR
```

**Example: "exchanged EUR to 105.00 USD on Gamma at 0.9500 EUR per USD":**

```beancount
2026-11-30 * "Exchange EUR to USD on Gamma" ^fx
  Assets:Broker:Gamma:Cash:EUR      -99.75 EUR
  Assets:Broker:Gamma:Cash:USD      105.00 USD @ 0.9500 EUR
```

**Wrong form (rejected with `Transaction does not balance`):** the same two legs with no price
annotation.

```beancount
; REJECTED: two currencies and no price
2026-11-30 * "Exchange USD to EUR on Beta" ^fx
  Assets:Broker:Beta:Cash:USD      -105.00 USD
  Assets:Broker:Beta:Cash:EUR       100.00 EUR
```

The valuation lenses (USD, EUR, GBP and the inflation-adjusted USD in the demo) are the currencies
the holdings are reported in. Cash in USD or EUR bridges to every declared lens through price
edges, so a cash balance is valued in every lens.

---

## 4c. Templates: dividends and yield

### 4c.1 Dividend: "received a dividend from <TICKER> on <Broker>"

A cash dividend is income: the broker credits the cash account and the income is booked to
`Income:Dividends` (amount-less; beancount balances it).

**Classification rule.** Use `Income:Dividends` only when the instrument PAYS a cash dividend (or
coupon). Do not confuse it with:
- `Income:Capital-Gains`: gain realized in a SALE (FIFO disposal) or a fund redemption.
- `Income:Yield`: interest accrued or distributed by a fund or deposit.

**Template:**

```beancount
2026-11-30 * "Dividend <TICKER> on <Broker>" ^dividend
  Assets:Broker:<Broker>:Cash:<CCY>   <amount> <CCY>     ; cash credited
  Income:Dividends                                        ; income (amount-less)
```

**Example: "received 3.20 USD dividend from WRLD on Alpha":**

```beancount
2026-11-30 * "Dividend WRLD on Alpha" ^dividend
  Assets:Broker:Alpha:Cash:USD   3.20 USD
  Income:Dividends
```

**Example: "received 1.50 EUR coupon from EUCB on Beta":**

```beancount
2026-11-30 * "Coupon EUCB on Beta" ^dividend
  Assets:Broker:Beta:Cash:EUR    1.50 EUR
  Income:Dividends
```

**Note:** when no real cash movement is visible (for example a payment withheld at source), the
agent confirms the net amount received before drafting.

### 4c.2 Yield accrual: "<fund> accrued / yielded / credited interest"

A yield-bearing product credits its return in one of three forms:
1. **Additional units** (more units at the NAV of the day): common in funds that reinvest
   automatically.
2. **Cash**: the fund or deposit distributes the return as a payment to a cash account.
3. **Parity units**: a managed account whose unit is worth exactly 1 unit of its currency
   (LEVUSD) credits its monthly result as new units priced `@ 1.00 USD`.

Interest on a fixed-term deposit is credited straight to the deposit account
(`Assets:Broker:Gamma:FixedTerm:USD`), which is a balance in USD.

**Form A, additional units (reinvested accrual):**

```beancount
2026-11-30 * "Yield <fund>" ^yield
  Assets:Broker:<Broker>:<COMMODITY>   <units> <COMMODITY> {<NAV> <CCY>}   ; units credited at the NAV of the day
  Income:Yield                                                              ; income (amount-less)
```

Use 6 decimals for units.

**Form B, cash (distributed yield):**

```beancount
2026-11-30 * "Yield <fund>" ^yield
  Assets:Broker:<Broker>:Cash:<CCY>   <amount> <CCY>   ; cash credited
  Income:Yield                                          ; income (amount-less)
```

**Form C, parity units (LEVUSD):**

```beancount
2026-11-30 * "Leveraged account monthly result" ^yield
  Assets:Broker:<Broker>:<PARITY>   <units> <PARITY> @ 1.00 <CCY>   ; 1 unit = 1 unit of net capital
  Income:Yield                                                      ; income (amount-less)
```

**Selection rule:** "I was credited X units" selects Form A. "I was credited $Y" or "it paid $Y
of interest" selects Form B. A monthly result on a parity account selects Form C. If it is
unclear, ask before drafting.

**Example: "MMEUR on Gamma accrued 1.250000 units at NAV 1.100000 EUR":**

```beancount
2026-11-30 * "Yield MMEUR on Gamma" ^yield
  Assets:Broker:Gamma:MMEUR   1.250000 MMEUR {1.100000 EUR}
  Income:Yield
```

*Derivation: 1.250000 x 1.100000 = 1.375 EUR of income (auto-balanced).*

**Example: "MMUSD on Alpha paid 11.20 USD of interest in cash":**

```beancount
2026-11-30 * "Yield MMUSD on Alpha" ^yield
  Assets:Broker:Alpha:Cash:USD   11.20 USD
  Income:Yield
```

**Example: "the Gamma fixed-term deposit credited 11.20 USD of interest":**

```beancount
2026-11-30 * "Term deposit interest on Gamma" ^yield
  Assets:Broker:Gamma:FixedTerm:USD   11.20 USD
  Income:Yield
```

**Example: "the leveraged account on Beta gained 80.95 USD this month":**

```beancount
2026-11-30 * "Leveraged account monthly result" ^yield
  Assets:Broker:Beta:LEVUSD   80.95 LEVUSD @ 1.00 USD
  Income:Yield
```

`Income:Yield` is for accrued or distributed interest. `Income:Capital-Gains` is for the NAV
difference realized at REDEMPTION.

---

## 5. Reference accounts

**Funding accounts** are the counter-posting of every instrument buy and sell. They are not cash
accounts: they stand for the broker's untracked settlement cash.

| Funding account | Broker |
|-----------------|--------|
| `Equity:Funding:Alpha` | Alpha |
| `Equity:Funding:Beta` | Beta |
| `Equity:Funding:Gamma` | Gamma |

**Cash accounts** exist only for cash-native operations (FX, fund subscriptions and redemptions,
dividends and yield). Each broker that holds them declares one per currency:

| Cash account | Currency | Used for |
|--------------|----------|----------|
| `Assets:Broker:<Broker>:Cash:USD` | USD | fund subscription/redemption, FX, USD dividends and yield |
| `Assets:Broker:<Broker>:Cash:EUR` | EUR | fund subscription/redemption, FX, EUR dividends and yield |

**Other accounts:**

| Account | Use |
|---------|-----|
| `Income:Capital-Gains` | Gain or loss realized in sells and fund redemptions (auto-balanced through FIFO) |
| `Income:Dividends` | Cash dividend or coupon received from an instrument (amount-less) |
| `Income:Yield` | Fund or deposit yield, as additional units or credited cash (amount-less) |
| `Income:Contributions` | External money entering the portfolio (fresh deposits). The leg is amount-less, so beancount posts it as the negative of the cash leg; a withdrawal is the reverse entry. See the contribution shapes below |
| `Expenses:Commissions` | Broker commissions and fees |
| `Equity:Reconciliation` | Visible plug that absorbs a reconciliation difference. It is never used as a funding leg |

**Contributions.** External money posts against `Income:Contributions` (amount-less) and lands
in one of two places: `Equity:Funding:<Broker>` when it funds instrument buys, or
`Assets:Broker:<Broker>:Cash:<CCY>` when it funds FX or fund operations.

```beancount
2026-11-30 * "Contribution: Alpha settlement" ^contribution
  Equity:Funding:Alpha                 300.00 USD       ; will fund instrument buys
  Income:Contributions

2026-11-30 * "Contribution: Alpha dollar savings" ^contribution
  Assets:Broker:Alpha:Cash:USD         100.00 USD       ; will fund FX or a fund subscription
  Income:Contributions
```

**Distinctions that matter:**
- `Equity:Funding:<Broker>` is the settlement leg for instrument buys and sells.
- `Assets:Broker:<Broker>:Cash:<CCY>` is real cash for cash-native operations. It belongs in
  Assets.
- `Income:Contributions` records genuinely new external money and is never reused as a funding
  leg for trades.
- `Equity:Reconciliation` makes a difference visible; it never funds a trade.

---

## 6. Onboarding a new instrument or account

When a statement names an instrument (commodity) that is not declared in
`<ledger dir>/accounts.beancount` (`demo/ledger/accounts.beancount` for the demo), the agent
cannot draft the transaction directly. The process is:

### 6.1 Propose the structural block

The agent proposes the block below and waits for the user to confirm before appending anything.

**For an instrument priced in USD** (for example an emerging-market equity fund, EMKT):

```beancount
; In <ledger dir>/accounts.beancount:
2025-01-01 commodity EMKT
  name: "Emerging-market equity fund"
2025-01-01 open Assets:Broker:Alpha:EMKT EMKT

; In PRICES_DIR/<year>.beancount (demo: demo/prices/2026.beancount):
2026-11-30 price EMKT  41.20 USD      ; USD resolves in every lens through the existing bridges
```

**For an instrument priced in EUR** (for example the European equity fund, EURX):

```beancount
; In PRICES_DIR/<year>.beancount (demo: demo/prices/2026.beancount):
2026-11-30 price EURX  77.46 EUR      ; EUR resolves in every lens through the existing bridges
```

**Parity instruments** (such as LEVUSD, where 1 unit = 1 USD of net capital) are declared under
`parity_instruments:` in the pricing file (`PRICING_FILE`, default `demo/pricing.yaml`), for
example `LEVUSD: USD`; the price pipeline (`scripts/fetch_prices.py`) then emits their price edges
to every lens. The agent proposes that entry together with the `commodity` and `open` lines.

**A complete price path is mandatory.** An instrument without a `price` directive in
`PRICES_DIR/<year>.beancount` is silently dropped from every portfolio valuation query. Always include a `price`
directive dated on the transaction day.

### 6.2 Confirm and validate before the trade

1. The user confirms the proposed structural block.
2. The agent appends `commodity` and `open` to `<ledger dir>/accounts.beancount` and the `price`
   line to `PRICES_DIR/<year>.beancount`.
3. Run `uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}"`; it must exit 0.
4. Only then draft the transaction and run `scripts/record.py`.

### 6.3 When it applies

| Situation | Action |
|-----------|--------|
| New instrument (not in `accounts.beancount`) | Propose commodity + open + price, confirm, append, then draft the trade |
| New destination broker account (transfer to a broker without that account) | Propose open, confirm, append, then draft the transfer |
| Price path already exists (later trade in the same instrument) | Append only the day's `price` line to `PRICES_DIR/<year>.beancount` |

---

## 7. Step by step

### Routine trade (existing instrument)

```
1. Classify verb -> type (section 2)
2. Extract slots; if any is missing -> ONE clarifying question (section 3)
3. Write the draft to pending/draft.beancount from the template (sections 4 to 4c)
4. uv run python scripts/record.py pending/draft.beancount --check-only
   `- RED -> show errors, fix the draft, retry
5. Show the previewed entry; once the user confirms:
   uv run python scripts/record.py pending/draft.beancount
   |- GREEN -> report that the journal was updated
   `- RED   -> report "not recorded" with the errors (journal unchanged)
6. uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}" -> confirm exit 0
```

### Structural trade (new instrument)

```
1-2. Same as routine
3. Detect that the instrument is not declared in <ledger dir>/accounts.beancount
4. Propose the commodity + open + price block and show it to the user
5. User confirms -> append to <ledger dir>/accounts.beancount and PRICES_DIR/<year>.beancount
6. uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}" -> confirm exit 0 with the new block
7. Draft the transaction and run record.py (steps 3 to 6 of the routine flow)
```

---

## 8. Common errors and fixes

| bean-check error | Likely cause | Fix |
|------------------|--------------|-----|
| `Transaction does not balance` | Wrong amount on a leg, `{}` missing on a sell, or an FX entry without the `@ <rate>` annotation | Leave `Equity:Funding` amount-less on buys; on sells put `{}` on the instrument leg and give the funding leg the explicit proceeds; on FX put the rate on the received leg |
| `Account X is not open` | New account not declared | Structural flow (section 6) |
| Booking failed (FIFO) | Quantity sold exceeds the available position, or the only lot is dated the same day | Check the quantity against the current position; check lot dates |
| `Commodity X not declared` | New instrument without `commodity` | Structural flow (section 6) |
| Missing price | A lens has no current price for an instrument or currency | Add the day's price to `PRICES_DIR/<year>.beancount` |

---

## 9. Command quick reference

```bash
# Validate a draft without appending (preview):
uv run python scripts/record.py pending/draft.beancount --check-only

# Append the draft to the journal (after the user confirms):
uv run python scripts/record.py pending/draft.beancount

# Check that the ledger loads cleanly:
uv run bean-check "${LEDGER_FILE:-demo/ledger/main.beancount}"

# Run all checks:
bash scripts/check.sh

# Current position per account:
uv run bean-query "${LEDGER_FILE:-demo/ledger/main.beancount}" "SELECT account, SUM(position) WHERE account ~ '^Assets' GROUP BY account"
```
