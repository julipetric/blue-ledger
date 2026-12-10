---
version: 1
slug: "frontend-src-routes-layout-svelte"
primary_target: "frontend/src/routes/+layout.svelte"
related_targets: ["frontend/src/lib/styles/app.css"]
---

## Scope

The whole web app shell and every page (`frontend/`): Dashboard, Holdings, Allocation, Alerts, Goals, Journal, Settings, Privacy & data, Assistant, sign-in. Visual system only: colour, type, illustration, chart palette. Data, API, routes, i18n meaning and trust controls stay as they are.

## Mode

Operate.

## Audience and job

Investors recording an operation from the phone and reviewing portfolio, allocation and plan at a desk; evaluators reading the public demo in one visit. Product truth lives in PRODUCT.md.

## Quality bar

The category standard at the craft level of Mercury, Wise and Stripe. Light and dark themes stay in step.

## Direction contract

- **THESIS:** Blue Ledger is a clean, precise finance app that is a little more fun than the category: one confident blue, a sun yellow and an iris violet carry the brand; the portfolio value sits in a solid blue card. It refuses the grey-and-one-accent SaaS screen.
- **OWN-WORLD:** Cool light-grey ground, white cards with 16px radius, a solid ledger-blue hero card with a sun disc breaking its corner, lens chips tinted blue / sun / iris, titles and big figures in Funnel Display, interface in Hanken Grotesk, flat two-colour spot illustrations (blue + sun, iris as a minor accent) in empty states.
- **STORY:** The visitor reads the portfolio value first, sees it in every lens, checks gain against cost and inflation, then moves to holdings, plan or the assistant; nothing about the colour hides a state or a number.
- **FIRST VIEWPORT:** Left rail with the wordmark, a filled Assistant button, and the section list. Page title in Funnel Display. A row of three lens cards: the base lens as a solid blue card with the figure at 56px, the other lenses as white cards with tinted chips. Below, the gain card and the inflation chart.
- **FORM:** Category standard chosen on the decision page (canon), steered "clear and precise, but a little more fun"; seed:fa7c249708440315.
- **FINISH:** "unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance"

## Open decisions

- How a fourth or later lens takes colour (series palette order after blue, sun, iris).
- Wordmark and favicon redraw in the new palette.
