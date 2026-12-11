# Visual system — design

Scope: colour, type, illustration and chart palette of `frontend/`. Layout, navigation,
components' behaviour, data, API, routes, i18n meaning and trust controls stay as they are.
Both locales (`en`, `es`) and both themes (light, dark) stay in step; the privacy and consent
texts keep their exact statements.

Direction brief: `.impeccable/surfaces/frontend-src-routes-layout-svelte.md`. Reference
sketch: `docs/superpowers/specs/assets/2026-12-10-visual-system-specimen.html`.

## Direction

Blue Ledger is a clean, precise finance app, a little more fun than the category. The craft
bar is Mercury, Wise and Stripe: aligned grids, a real type scale, clear states. The fun comes
from three places only:

- **Colour.** A confident ledger blue, a sun yellow and an iris violet carry the brand. The
  portfolio value sits in a solid blue card with a sun disc breaking its corner.
- **Titles with character.** Funnel Display for page titles, panel titles and large figures.
- **Illustration.** Flat spot illustrations in empty states, onboarding and the sandbox.

Motion stays functional (150–250 ms state changes, no celebratory animation).

## Colour

Strategy: neutrals plus three brand colours with fixed jobs. Semantic colours (gain, loss,
warning) are never used for decoration, and brand colours never stand in for them.

| Role | Light | Dark | Job |
|---|---|---|---|
| `--paper` | `#f4f5f8` | `#0d1220` | page ground |
| `--sheet` | `#ffffff` | `#151c2e` | cards, rail, inputs |
| `--band` | `#eef0f4` | `#1b2338` | table headers, group rows, segmented controls |
| `--row-hover` | `#f7f8fb` | `#19213a` | table row hover |
| `--rule` | `#e3e6ec` | `#263049` | hairlines |
| `--control-border` | `#8a93a6` | `#5d6987` | input and control borders (≥ 3:1 on `--sheet`) |
| `--ink` | `#0f1729` | `#e8ecf5` | text |
| `--ink-soft` | `#5a6377` | `#9aa5bd` | secondary text (≥ 4.5:1 on paper and sheet) |
| `--accent` | `#2b55e6` | `#86a2ff` | primary actions, links, focus, selection, the hero card |
| `--accent-wash` | `#eef1ff` | `#1c2650` | selected nav item, accent chips |
| `--on-accent` | `#ffffff` | `#0d1220` | text on a solid accent |
| `--sun` | `#ffc83d` | `#ffd25e` | brand moments: hero disc, demo banner, illustration, the assistant dot |
| `--sun-wash` / `--sun-ink` | `#fff4cc` / `#6b4e00` | `#3a3014` / `#ffe08f` | sun chips and banners |
| `--iris` | `#6e4ff0` | `#a993ff` | minor accents: tags, badges, the third lens, illustration details |
| `--iris-wash` / `--iris-ink` | `#f1edff` / `#5b3fd0` | `#261f4d` / `#c4b5ff` | iris chips |
| `--green` / `--green-wash` | `#0f7a53` / `#e2f5ec` | `#4fd19b` / `#173a30` | gains, within limits |
| `--red` / `--red-wash` | `#c0352a` / `#fdebe8` | `#ff8a7a` / `#3d1f24` | losses, breached caps, destructive actions |
| `--amber` / `--amber-wash` | `#955a00` / `#fdf1dc` | `#f2b84b` / `#3a2e14` | warnings, off target |

The hero card keeps `#2b55e6` with white text in both themes (5.9:1).

**Lenses.** Lens chips and lens series take brand colours in declaration order: blue, sun,
iris. From the fourth lens on, the chip is `--band` with `--ink` text and a leading dot in
the series colour of its position, so chip text stays AA.

**Series** (charts with no configured colour), each ≥ 3:1 against `--sheet`:

| Light | `#2b55e6` `#b07d00` `#6e4ff0` `#0d8284` `#c2418a` `#5a6377` `#d9572f` `#2b8455` |
|---|---|
| Dark | `#86a2ff` `#ffd25e` `#a993ff` `#4cc9c9` `#f08cc4` `#9aa5bd` `#ff9a73` `#6fd39a` |

Coral and green sit last in the series, so the first six items never sit next to a loss or gain
colour of the same hue. Sun as a line or mark on a light sheet uses `#b07d00` (the raw sun is 1.6:1). Gains and losses
keep their sign (`+` / `−`) or a ▲ ▼ mark beside the colour.

## Type

| Role | Face | Use |
|---|---|---|
| Display | Funnel Display (variable) | page titles, panel titles, lens figures, KPI figures, empty-state headings |
| Interface | Hanken Grotesk (variable) | navigation, body, tables, buttons, labels |
| Code | Martian Mono (variable) | journal text, the beancount detail of a proposal card, and the second-factor setup key only |

- Funnel Display replaces Newsreader; Martian Mono leaves the board figures.
- Figures everywhere use tabular numerals.
- Scale: fixed rem steps, ratio 1.25 on 16px; captions never below `0.8125rem`. The hero
  figure is `3.5rem` desktop, `2.5rem` at 360px.
- Display weight 700 for titles and figures, 650 for panel titles; tracking `-0.02em` to
  `-0.03em` at display sizes.

## Shape and elevation

Cards `16px` radius, controls `10px`, chips and tracks fully round. One elevation level:
cards and popovers carry a soft two-layer shadow; elements inside a card carry none.

## Dashboard lens row

Three cards on one row (desktop), stacking below 48rem:

- The base lens is a solid `--accent` card: a lens chip, the figure in Funnel Display, the
  gain since the first contribution as a pill, the source line. A sun disc sits on the top-right
  corner, cropped by the card; it is decorative and hidden from assistive technology.
- Other lenses are white cards: a tinted lens chip, the figure, the source line.

## Illustration

Flat spot illustrations, about 150 × 120 px, built from rounded rectangles and circles:
`--accent` outlines and fills, `--sun` for the one highlighted object, `--iris` for small
details, `--accent-wash` / `--sun-wash` as backing shapes. No gradients, no people, no
outlines heavier than 3px. Each is an inline SVG component with `aria-hidden="true"`; the
heading and text carry the meaning. Both themes use the dark-theme token values in dark.

Where they appear: empty Journal, no goals, no alerts, no allocation rules, the assistant
before the first message, the sandbox welcome, and the sign-in page.

## Wordmark and favicon

A rounded `--accent` square with three ledger lines, the last in `--sun`, beside "Blue Ledger"
in Funnel Display. The favicon is the square alone.

## Acceptance criteria

- Every token above is defined in both theme blocks of `app.css`; no colour literal remains in
  components or `charts.js` outside the token definitions.
- Newsreader is removed from dependencies and CSS; Funnel Display is self-hosted like the other
  faces.
- Every text pair meets WCAG AA (4.5:1 body, 3:1 large text, controls and chart marks) in both
  themes.
- Every page is reviewed in both themes at 1440px and 360px, with screenshots.
- Empty states listed under Illustration show their illustration in both themes.
- `en` and `es` render without clipping in titles set in Funnel Display.
- DESIGN.md and `.impeccable/design.json` are written from the built system.
