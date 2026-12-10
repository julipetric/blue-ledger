# UI refresh — design

Scope: the look and layout of `frontend/`. No change to data, API, i18n keys' meaning, trust
controls or routes. Both locales (`en`, `es`) stay in step; the privacy and consent texts keep
their exact statements.

## Review of the current UI

- **One idea, spent thinly.** The ledger-paper identity (blue ink, red margin ink) is right for
  the product but only shows in the wordmark and the dark board. Everything else is
  light-grey sections on a light-grey page with 0.8rem captions.
- **No surfaces.** Sections have no containers, so a page is a long unbroken scroll and the
  eye has no resting places. Radius is a flat 3px everywhere; there is no depth.
- **The first screen does not lead with the number.** The portfolio value sits in a small
  board next to a text table; the three lenses read at nearly the same weight.
- **Header is cramped.** Nine tabs, a sign-in button, a language select and a theme button
  share two thin rows of outlined 12px controls. The assistant, the product's centre, is one
  pill among tabs.
- **Charts look default.** Washed-out treemap tiles with unreadable labels, an unframed
  stacked area, thin bars. Chart colours are not tied to the palette's weight.
- **Tables are plain text.** No row affordance, headers barely distinguishable.
- **Type has one voice.** A single grotesque for titles, body and captions.

## Direction

Blue Ledger is blue ink on ledger paper, read like an exchange-house board. The one bold
element is the **board**: the dashboard opens with the portfolio value in every lens, set as
large board figures on a deep ultramarine slab. Everything around it is quiet: white
panels on cool paper, one accent, restrained shadows.

### Tokens

Light:

| Token | Value | Role |
|---|---|---|
| `--paper` | `#eaeff5` | page ground |
| `--sheet` | `#ffffff` | panels, inputs |
| `--rule` / `--rule-strong` | `#d6dfea` / `#aebfd1` | hairlines, control borders |
| `--ink` | `#0e1a3b` | text |
| `--ink-soft` | `#52627f` | secondary text (contrast ≥ 4.5:1 on paper and sheet) |
| `--accent` | `#1d3fd0` | blue ink: links, primary actions, focus, selected |
| `--accent-wash` | `#e2e8fc` | accent tint |
| `--red` / `--green` / `--amber` | `#c0301f` / `#1c7a50` / `#9a6200` | losses and breaches / gains / warnings, each with a `-wash` |
| `--board` | `#0b1850` | the board slab (same in both themes, darker in dark) |

Dark keeps the navy family: `--paper #0a1128`, `--sheet #111a3a`, accent `#8fa8ff`.
Series colours stay distinct in hue and are validated for contrast on both sheets.

Radii are hierarchical: panels `14px`, controls `8px`, tags and tracks fully round, the board
`18px`. Shadows exist on one level only: panels and popovers get a soft two-layer shadow; flat
elements inside a panel have none.

### Type

- **Newsreader** (variable, optical size): page titles, panel titles, the board's lens
  names. Gives the product an editorial, ledger-book voice.
- **Hanken Grotesk** (variable): interface, tables, body.
- **Martian Mono** (variable): board figures and journal text only.
- Scale stays modular (ratio 1.25) with two larger steps for the board. Captions are never
  below `0.8125rem`. Body lines stay under 70 characters; Newsreader body copy gets
  line-height 1.6, Hanken 1.5.

### Layout

Desktop (≥ 64rem): a fixed left rail (14rem) with the wordmark, the section list with an icon
each, the assistant as a distinct entry at the top of the list, and at the bottom the
account menu, language and theme controls. Content column max 70rem, left-aligned, panels on
a 12-column grid. Below 64rem: a compact sticky top bar (wordmark, account, theme/language in
a menu) and the section list as a horizontally scrolling tab row under it, as today.

```
┌────────┬───────────────────────────────────────────────┐
│ ▤ Blue │ Portfolio on 30 Nov 2026            (serif h1) │
│ Ledger │ ┌─────────────── board (ultramarine) ────────┐ │
│        │ │ US dollars        Euros      Dollars Jan23 │ │
│ ✦ Ask  │ │ $49,398.62        €48,687    $43,740       │ │
│ Dash   │ └────────────────────────────────────────────┘ │
│ Hold…  │ ┌ since first contribution ┐ ┌ vs inflation ┐ │
│ Alloc  │ ┌──────────── chart panel ──────────────────┐  │
│ …      │ ┌ needs attention ┐ ┌ next goal ┐             │
│ ────   │                                                │
│ Sign in│                                                │
│ EN ◐   │                                                │
└────────┴───────────────────────────────────────────────┘
```

### Components

- **Panel** (`.panel`): white sheet, 1px `--rule` border, panel radius, shadow, `--space-5`
  padding. Panel title in Newsreader with an optional lead sentence in `--ink-soft`. A page
  is a stack of panels; sections that were bare headings become panels.
- **Board** (`LensBoard`): lead lens large (`clamp(2.6rem, 6vw, 4.5rem)` Martian Mono), other
  lenses beside it on wide screens and below on narrow. Lens name in Newsreader, note in
  `--board-soft`. On first load of the dashboard the figures settle in with a short
  tabular-numeral roll (≤ 450 ms); this is the page's only unprompted motion and is off under
  `prefers-reduced-motion`.
- **Tables** (`table.ledger`): header row in `--ink-soft` semibold on a tinted band, rows
  with a hover wash, numeric columns right-aligned in tabular numerals, totals with the
  double rule. Wide tables scroll inside their panel.
- **Controls**: buttons 38px tall, primary solid accent with a pressed state; segmented
  control as a sliding-thumb pill; inputs with a visible focus ring (2px accent, 2px offset);
  tags keep word + colour.
- **Charts** (`charts.js`): rounded treemap tiles with 3px gaps, white labels on tiles dark
  enough for contrast and ink labels on light ones, brokers as headers; area and line charts
  with a 2px stroke, softer gridlines, and a tooltip styled as a small panel; bar charts with
  rounded ends.
- **Empty, loading and error states**: each says what is missing and what to do next, inside a
  panel, with the same voice as the rest of the interface.
- **Motion**: transitions only answer an action (hover, press, open, switch tab). Nothing
  else animates on load except the board figures.

## Quality floor

Responsive from 360px; keyboard focus visible everywhere; text and chart elements meet
WCAG AA in both themes; `prefers-reduced-motion` respected; no layout shift when fonts load
(`font-display: swap` with metric-matched fallbacks where the package offers them).

## Acceptance

1. Every route renders in light and dark at 1440px and 390px with no overflow, clipped text,
   or unstyled element.
2. `npm run build` and `npm test` pass in `frontend/`.
3. No hard-coded colour outside `app.css` token blocks and `charts.js`.
4. `scripts/privacy_guard.py` passes.
