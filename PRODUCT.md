# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Two audiences carry equal weight:

- **Investors keeping their own books.** Anyone who holds investments in one or several
  currencies, in any country, and wants an honest picture of what they own, valued in the
  currencies that matter to them. They know investing; they are not expected to know
  double-entry accounting. Argentina (pesos, MEP and CCL dollar rates, CER-adjusted pesos) is
  one preset among others, not the target market.
- **People evaluating the project.** Visitors to the public demo and the repository who
  want to see what the product does and how it is built, without creating an account. The
  sandbox ("Try it without an account") and the demo dataset exist for them.

Investors split their time between devices: they record an operation from the phone, often
right after making it at their broker, and review the portfolio, allocation and plan at a
desk.

## Product Purpose

Blue Ledger is a multi-currency investment tracker you talk to. The person tells the
assistant what they bought, sold, received or moved; the assistant reads the portfolio,
prepares the accounting entry and shows it as a plain summary card. Nothing is written until
the person presses **Record**. Underneath, the books are plain-text double-entry
(beancount), validated by the engine before every write.

Success means an investor trusts the numbers enough to stop keeping a parallel spreadsheet,
and an evaluator understands the product and its trust model from the demo alone.

## Positioning

- **Conversation in, validated double-entry out.** Entries come from natural language, but
  the card is built by the engine from the checked draft, never from the model's words, and
  the book must load, balance and price every holding before anything is appended.
- **Currency lenses.** One portfolio valued at once in a base currency, exchange-rate
  currencies and inflation-adjusted currencies.
- **Confidentiality as a feature.** Per-user encryption at rest, row-level isolation, a scope
  guard before the model, the assistant off until consent, and a single page where the
  person controls retention, sees activity, exports and deletes.

## Operating Context

- Recording: a short chat with the assistant, a proposal card, Record or Discard.
- Reviewing: Dashboard, Holdings, Allocation, Alerts, Goals, Journal and Settings, plus the
  Privacy & data page.
- Planning: a planning lens, savings goals with funding progress and an ETA, allocation rules
  and targets, drift alerts, a benchmark against inflation or uninvested cash.
- The demo runs on precomputed views of a fictional portfolio; accounts run on the hosted
  service.

## Capabilities and Constraints

- SvelteKit 2 + Svelte 5 static SPA with ECharts; FastAPI on Vercel; Supabase (Postgres,
  Auth) and Upstash Redis; the assistant on the Claude API with a Haiku guard.
- UI ships in English and Spanish (`frontend/src/lib/locales/`); both locales stay in step.
  Privacy and consent texts keep their exact statements in both.
- The assistant only proposes. Entries are written from the Record action; the card comes
  from the engine (`vault.describe`).
- Every limit (guard, quotas, spend cap, missing configuration) fails closed, and the UI
  must present those states plainly.
- Activity descriptions name categories, never values.
- Terminology: *book* / *journal*, *entry*, *proposal* (the card), *lens* (a valuation
  currency), *goal*, *rule* / *target*, *drift alert*, *sandbox*.
- The repository is public: product surfaces, copy and assets never contain real financial
  data, names of real people or the brokers the owner uses. Brokers in examples are
  `Alpha`, `Beta`, `Gamma`; tickers are fictional.

## Brand Commitments

- Name: **Blue Ledger**, after the informal "blue" dollar rate and *blue chip*.
- Voice: plain, precise, unhyped. The assistant answers in the person's language and stays
  on topic. Copy states what happens to data exactly, without reassurance language.
- Visual bar: the finance-app category standard, executed at the craft level of Mercury,
  Wise and Stripe, a little more playful than them through colour, title type and
  illustration. It must never read as a generic SaaS screen or lose the seriousness of
  bookkeeping.

## Evidence on Hand

- Live public demo with fictional data and a sandbox: https://blue-ledger-rose.vercel.app
- Demo dataset: `demo/`; Argentine preset: `presets/argentina/`.
- No testimonials, user counts, press or benchmarks exist; do not invent them.

## Product Principles

1. **The person decides.** Nothing enters the books without an explicit Record; the
   assistant proposes, the engine checks, the person confirms.
2. **The numbers are the product.** Values, lenses and gains come from the validated book and
   must read clearly before anything else on a screen.
3. **Say exactly what happens to data.** Trust is earned by precise, verifiable statements and
   controls the person can see and use.
4. **One portfolio, many currencies.** Every view respects the lenses the person declared.
5. **Works for a stranger in one visit.** The demo and sandbox must make the product
   understandable without an account or prior context.

## Accessibility & Inclusion

- Secondary text keeps a contrast of at least 4.5:1 on its backgrounds in both themes.
- Light and dark themes; layouts work down to 360px wide.
- Gains and losses never rely on color alone.
