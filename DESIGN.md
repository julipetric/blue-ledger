---
name: Blue Ledger
description: A clean, precise multi-currency investment tracker, a little more fun than the category.
colors:
  paper: "#f4f5f8"
  paper-dark: "#0d1220"
  sheet: "#ffffff"
  sheet-dark: "#151c2e"
  band: "#eef0f4"
  band-dark: "#1b2338"
  row-hover: "#f7f8fb"
  row-hover-dark: "#19213a"
  rule: "#e3e6ec"
  rule-dark: "#263049"
  control-border: "#8a93a6"
  control-border-dark: "#5d6987"
  ink: "#0f1729"
  ink-dark: "#e8ecf5"
  ink-soft: "#5a6377"
  ink-soft-dark: "#9aa5bd"
  accent: "#2b55e6"
  accent-dark: "#86a2ff"
  accent-wash: "#eef1ff"
  accent-wash-dark: "#1c2650"
  on-accent: "#ffffff"
  on-accent-dark: "#0d1220"
  hero: "#2b55e6"
  on-hero: "#ffffff"
  sun: "#ffc83d"
  sun-dark: "#ffd25e"
  sun-wash: "#fff4cc"
  sun-wash-dark: "#3a3014"
  sun-ink: "#6b4e00"
  sun-ink-dark: "#ffe08f"
  sun-mark: "#b07d00"
  sun-mark-dark: "#ffd25e"
  iris: "#6e4ff0"
  iris-dark: "#a993ff"
  iris-wash: "#f1edff"
  iris-wash-dark: "#261f4d"
  iris-ink: "#5b3fd0"
  iris-ink-dark: "#c4b5ff"
  green: "#0f7a53"
  green-dark: "#4fd19b"
  green-wash: "#e2f5ec"
  green-wash-dark: "#173a30"
  red: "#c0352a"
  red-dark: "#ff8a7a"
  red-wash: "#fdebe8"
  red-wash-dark: "#3d1f24"
  amber: "#955a00"
  amber-dark: "#f2b84b"
  amber-wash: "#fdf1dc"
  amber-wash-dark: "#3a2e14"
  series-1-blue: "#2b55e6"
  series-1-blue-dark: "#86a2ff"
  series-2-ochre: "#b07d00"
  series-2-ochre-dark: "#ffd25e"
  series-3-iris: "#6e4ff0"
  series-3-iris-dark: "#a993ff"
  series-4-teal: "#0d8284"
  series-4-teal-dark: "#4cc9c9"
  series-5-magenta: "#c2418a"
  series-5-magenta-dark: "#f08cc4"
  series-6-slate: "#5a6377"
  series-6-slate-dark: "#9aa5bd"
  series-7-coral: "#d9572f"
  series-7-coral-dark: "#ff9a73"
  series-8-green: "#2b8455"
  series-8-green-dark: "#6fd39a"
typography:
  display:
    fontFamily: "Funnel Display Variable, system-ui, sans-serif"
    fontSize: "clamp(1.953rem, 4.2vw, 2.441rem)"
    fontWeight: 700
    lineHeight: 1.15
    letterSpacing: "-0.03em"
  figure-hero:
    fontFamily: "Funnel Display Variable, system-ui, sans-serif"
    fontSize: "clamp(1.75rem, 12cqi, 3.5rem)"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.03em"
    fontFeature: "tnum"
  figure:
    fontFamily: "Funnel Display Variable, system-ui, sans-serif"
    fontSize: "clamp(1rem, 13cqi, 2rem)"
    fontWeight: 700
    lineHeight: 1.1
    letterSpacing: "-0.03em"
    fontFeature: "tnum"
  headline:
    fontFamily: "Funnel Display Variable, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 650
    lineHeight: 1.25
    letterSpacing: "-0.02em"
  title:
    fontFamily: "Hanken Grotesk Variable, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 650
    lineHeight: 1.3
  body:
    fontFamily: "Hanken Grotesk Variable, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
  label:
    fontFamily: "Hanken Grotesk Variable, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 600
    lineHeight: 1.4
  code:
    fontFamily: "Martian Mono Variable, ui-monospace, monospace"
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  panel: "16px"
  control: "10px"
  tile: "6px"
  full: "999px"
spacing:
  space-1: "4px"
  space-2: "8px"
  space-3: "12px"
  space-4: "16px"
  space-5: "24px"
  space-6: "32px"
  space-7: "48px"
  space-8: "64px"
components:
  button-primary:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    typography: "{typography.body}"
    rounded: "{rounded.control}"
    padding: "0 16px"
    height: "38px"
  button-secondary:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "0 16px"
    height: "38px"
  button-secondary-hover:
    backgroundColor: "{colors.band}"
  button-small:
    typography: "{typography.label}"
    padding: "0 12px"
    height: "32px"
  input:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.control}"
    padding: "8px 12px"
    height: "38px"
  panel:
    backgroundColor: "{colors.sheet}"
    rounded: "{rounded.panel}"
    padding: "24px"
  hero-card:
    backgroundColor: "{colors.hero}"
    textColor: "{colors.on-hero}"
    rounded: "{rounded.panel}"
    padding: "24px"
  lens-card:
    backgroundColor: "{colors.sheet}"
    textColor: "{colors.ink}"
    rounded: "{rounded.panel}"
    padding: "24px"
  lens-chip-1:
    backgroundColor: "{colors.accent-wash}"
    textColor: "{colors.accent}"
    rounded: "{rounded.full}"
    padding: "4px 12px"
  lens-chip-2:
    backgroundColor: "{colors.sun-wash}"
    textColor: "{colors.sun-ink}"
    rounded: "{rounded.full}"
    padding: "4px 12px"
  lens-chip-3:
    backgroundColor: "{colors.iris-wash}"
    textColor: "{colors.iris-ink}"
    rounded: "{rounded.full}"
    padding: "4px 12px"
  lens-chip-neutral:
    backgroundColor: "{colors.band}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
    padding: "4px 12px"
  tag:
    backgroundColor: "{colors.iris-wash}"
    textColor: "{colors.iris-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.full}"
    padding: "1.6px 10px"
  nav-item-current:
    backgroundColor: "{colors.accent-wash}"
    textColor: "{colors.accent}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "40px"
  nav-assistant:
    backgroundColor: "{colors.accent}"
    textColor: "{colors.on-accent}"
    rounded: "{rounded.control}"
    padding: "0 12px"
    height: "40px"
  segmented:
    backgroundColor: "{colors.band}"
    textColor: "{colors.ink-soft}"
    rounded: "{rounded.full}"
    padding: "3px"
  segmented-selected:
    backgroundColor: "{colors.accent-wash}"
    textColor: "{colors.accent}"
---

# Design System: Blue Ledger

## Overview

**Creative North Star: "The Ledger in Daylight"**

Blue Ledger is a ledger kept in good light: the precision of a finance tool, with the colour and warmth that the category usually drains out. The ground is a cool light grey; every surface is a white sheet with a hairline edge and one soft shadow; figures sit in tabular numerals so columns of amounts align. Against that order, three brand colours with fixed jobs carry the personality. Ledger blue is the voice of action and of the portfolio value itself, which sits in a solid blue card. Sun yellow is reserved for brand moments: the disc that breaks the corner of that card, the demo banner, the dot on the Assistant entry, the highlighted object of an illustration. Iris violet handles the small accents.

The fun is confined to three places: colour, titles in Funnel Display with character, and flat spot illustrations in empty states. Everything else stays category-standard at the craft level of Mercury, Wise and Stripe: aligned grids, a real type scale, clear states. The system refuses the grey-and-one-accent SaaS screen, and it equally refuses decoration that hides a state or a number. Gains, losses and warnings keep their semantic colours and never lend them to decoration.

Light and dark themes are one system. They define the same token names, every text pair reaches 4.5:1 and every mark 3:1 in both, and the hero card is the one surface that does not change between them.

**Key Characteristics:**
- Cool grey paper, white sheets, 16px panel radius, one shadow level.
- A solid ledger-blue hero card (`#2b55e6`, white text) with a sun disc cropping its top-right corner, identical in both themes.
- Funnel Display for titles and figures, Hanken Grotesk for interface, Martian Mono for code only.
- Lenses coloured by position: blue, sun, iris, then neutral chips with a series-coloured dot.
- Flat two-colour spot illustrations drawn only from theme tokens.
- Functional motion: quick colour feedback, 150 to 250 ms state changes.

## Colors

Neutrals plus three brand colours with fixed jobs, and a semantic set that never decorates. Every colour is a token defined in both theme blocks of `frontend/src/lib/styles/app.css`; the frontmatter lists the light value under the token name and the dark value under `-dark`.

### Primary
- **Ledger Blue** (`--accent`, #2b55e6 light / #86a2ff dark): primary buttons, links, focus rings, the current navigation item, the selected segment, progress fills, the filled Assistant entry. `--accent-wash` (#eef1ff / #1c2650) backs selected items and the first lens chip; `--on-accent` (#ffffff / #0d1220) is text and glyphs on solid accent.
- **Hero Blue** (`--hero` #2b55e6, `--on-hero` #ffffff, both themes): the lead lens card and the wordmark square. It stays this exact pair in dark, where `--accent` lightens.

### Secondary
- **Sun Yellow** (`--sun`, #ffc83d / #ffd25e): brand moments only: the hero disc, the wordmark's short line, the Assistant sun dot, the highlighted object in illustrations. `--sun-wash` (#fff4cc / #3a3014) with `--sun-ink` (#6b4e00 / #ffe08f) forms the demo banner and the second lens chip. `--sun-mark` (#b07d00 / #ffd25e) is the sun as a line or mark on a sheet, where raw sun would not reach 3:1.

### Tertiary
- **Iris Violet** (`--iris`, #6e4ff0 / #a993ff): minor accents: default tags, the third lens, small illustration details. `--iris-wash` (#f1edff / #261f4d) with `--iris-ink` (#5b3fd0 / #c4b5ff) forms tags and the third lens chip.

### Neutral
- **Paper** (`--paper`, #f4f5f8 / #0d1220): the page ground.
- **Sheet** (`--sheet`, #ffffff / #151c2e): panels, cards, the rail, inputs, popovers, tooltips; also the gap colour between treemap tiles.
- **Band** (`--band`, #eef0f4 / #1b2338): table header bands, segmented tracks, hover fills of quiet controls, neutral lens chips, loading bars.
- **Row Hover** (`--row-hover`, #f7f8fb / #19213a): ledger table row hover.
- **Rule** (`--rule`, #e3e6ec / #263049): hairlines between regions, panel edges, progress tracks, chart gridlines.
- **Control Border** (`--control-border`, #8a93a6 / #5d6987): borders of inputs and buttons and chart axes; reaches 3:1 on the sheet.
- **Ink** (`--ink`, #0f1729 / #e8ecf5) and **Soft Ink** (`--ink-soft`, #5a6377 / #9aa5bd): text and secondary text; both reach 4.5:1 on paper and sheet.

### Semantic
- **Gain Green** (`--green` #0f7a53 / #4fd19b, wash #e2f5ec / #173a30): gains, within limits, success notices.
- **Loss Red** (`--red` #c0352a / #ff8a7a, wash #fdebe8 / #3d1f24): losses, breached caps, errors, destructive actions.
- **Warning Amber** (`--amber` #955a00 / #f2b84b, wash #fdf1dc / #3a2e14): warnings and off-target states.

### Series
Charts with no configured colour take `--series` in this order: blue, ochre, iris, teal, magenta, slate, coral, green (light #2b55e6 #b07d00 #6e4ff0 #0d8284 #c2418a #5a6377 #d9572f #2b8455; dark #86a2ff #ffd25e #a993ff #4cc9c9 #f08cc4 #9aa5bd #ff9a73 #6fd39a). Each reaches 3:1 on the sheet and carries a 4.5:1 label in either `--on-accent` or `--ink`.

### Named Rules
**The Fixed Jobs Rule.** Blue acts, sun celebrates the brand, iris annotates; green, red and amber only report state. A brand colour never stands in for a gain or loss, and a semantic colour never decorates.

**The Theme Block Rule.** Colour literals live only in the two `:root` theme blocks of `app.css` (and the `--shadow-panel` values); components, illustrations and the chart theme read tokens. `charts.js` reads them from `<html>` at render time because canvas cannot resolve CSS variables. `tests/style-lint.test.js` fails on any other literal, and `tests/tokens.test.js` pins every value above in both themes.

**The Contrast Floor Rule.** Text pairs reach 4.5:1 and control borders, focus rings and chart marks reach 3:1, in both themes. A new pairing is added to the pair lists in `tests/tokens.test.js` before it ships.

**The Coral and Green Last Rule.** The series puts coral and green in the seventh and eighth places, so the first six series colours never sit beside a loss or gain hue.

**The Stable Palette Rule.** A series colour belongs to an id, not to a row position: `paletteFor` assigns by the id's place in the declared order (then in the known remainder), so a holding, bucket or broker keeps its colour when a view sorts or filters. A colour configured in the book always wins over the palette.

## Typography

**Display Font:** Funnel Display Variable (system-ui fallback), for page titles, panel titles, empty-state headings, the wordmark and every large figure. Its confident, slightly quirky forms are where the type carries the brand.
**Body Font:** Hanken Grotesk Variable (system-ui fallback), for navigation, body, tables, buttons and labels: neutral, legible at small sizes.
**Code Font:** Martian Mono Variable (ui-monospace fallback), for code only: journal text, the beancount detail of a proposal, and the second-factor setup key.

The scale is a 1.25 modular scale on 16px (`--step--1` 0.8125rem through `--step-5` 3.052rem). All figures use tabular numerals (`font-variant-numeric: tabular-nums` on `html`). Headings balance their lines.

### Hierarchy
- **Display** (700, clamp(1.953rem, 4.2vw, 2.441rem), line-height 1.15, -0.03em): page titles (`h1`).
- **Hero figure** (700, clamp(1.75rem, 12cqi, 3.5rem), line-height 1.1, -0.03em, no wrap): the lead lens value. It scales with its card's inline size so a 16-character amount stays on one line.
- **Figure** (700, clamp(1rem, 13cqi, 2rem), line-height 1.1, -0.03em, no wrap): values on the other lens cards, same container-relative scaling.
- **Headline** (Funnel Display 650, 1.25rem, line-height 1.25, -0.02em): panel and section titles (`h2`) and empty-state messages.
- **Title** (Hanken Grotesk 650, 1rem, line-height 1.3): `h3` and table row headers.
- **Body** (400, 1rem, line-height 1.5, measure 68ch): prose and table cells.
- **Label** (600, 0.8125rem): field labels, table header bands, tags, chips, small buttons. Captions never go below 0.8125rem.

### Named Rules
**The Code Face Rule.** Martian Mono (`--font-figure`) appears only in the journal page, `ConfirmCard`, the assistant page's proposal detail and `SecondFactor`; `tests/style-lint.test.js` enforces the list. Figures are set in Funnel Display or Hanken Grotesk, never in the mono.

## Layout

A page is a stack of panels on paper. Content sits in a column capped at `--page-width` (70rem); prose is capped at `--measure` (68ch). Spacing follows a 4px grid (`--space-1` 4px to `--space-8` 64px): panels pad 24px (16px below 36rem), sections open 32px apart, panels 24px apart, panel headers sit 16px above their content.

From 64rem up the shell is a two-column grid: a fixed 14rem left rail (wordmark, the filled Assistant entry, the section list with 20px stroke icons, then account, language and theme controls behind a hairline) beside the content, padded 32px. Below 64rem the rail becomes a sticky top bar on the sheet with a horizontally scrolling tab row; current tabs carry a 3px accent underline and language and theme move into a popover. Below 30rem the wordmark steps down to 1.2rem.

The dashboard's lens row is a wrapping flex row with 16px gaps: the hero card grows 1.45 times as fast as the others (basis 22rem), other cards have basis 12rem and cap at 24rem, and a lone hero takes a 36rem basis without stretching. Below 48rem every card takes its own row. Wide ledger tables scroll inside their panel.

Breakpoints: 30rem, 36rem, 48rem, 64rem.

## Elevation & Depth

One elevation level. Panels, cards on the lens row, popovers and chart tooltips carry `--shadow-panel`; anything inside a panel is flat, separated by hairlines and tinted bands instead.

**Shadow Vocabulary**
- **Panel** (light: `0 1px 2px rgb(15 23 41 / 0.05), 0 6px 20px -6px rgb(15 23 41 / 0.12)`; dark: `0 1px 2px rgb(0 0 0 / 0.3), 0 8px 24px -8px rgb(0 0 0 / 0.55)`): the single soft two-layer lift.

Standalone framed blocks on paper (`.card`: sign-in, onboarding) are flat: a hairline and the panel radius, no shadow.

### Named Rules
**The One Lift Rule.** If it is not a panel, a popover or a tooltip, it has no shadow.

## Shapes

Radii are hierarchical: panels, cards and popovers at 16px, controls (buttons, inputs, nav items, table header ends, tooltips) at 10px, and chips, tags, pills, segmented tracks, progress tracks and the sun dot fully round. Treemap group tiles round at 8px and position tiles at 6px, separated by 3px gaps in the sheet colour; bars round their top corners at 4px.

Borders are 1px hairlines in `--rule`, or `--control-border` where a control must reach 3:1. Ledger totals close with a 3px double rule; empty states sit in a 1px dashed rule frame.

The hero card's sun disc is the signature form: an 8rem circle (6rem below 48rem) offset 2.5rem (2rem) beyond the top-right corner and cropped by the card's overflow. The chip stops short of the disc's reach, and the gap under it keeps the figure below the disc's lower edge, since white text on sun does not reach 3:1.

The wordmark is a 28-unit rounded square (rx 8) in `--hero` with two `--on-hero` ledger lines and a shorter `--sun` line, beside "Blue Ledger" in Funnel Display 700. The favicon is the same square with literal colours.

## Components

### Buttons
Quiet by default, one solid action per context.
- **Primary:** solid `--accent` with `--on-accent` text, 10px radius, 38px tall, 0 16px padding, weight 600. Hover mixes the accent 88% toward ink; active mixes 76%.
- **Secondary:** sheet background, `--control-border` edge, ink text. Hover fills `--band` and darkens the edge to soft ink.
- **Danger:** red text and edge on sheet; hover fills `--red-wash`.
- **Small:** 32px tall, 0 12px padding, label size.
- All buttons drop 1px on press, dim to 55% opacity when disabled, and take the global 2px accent focus ring offset 2px.

### Lens board (signature)
The portfolio value in every configured lens, one card per lens, the planning lens first.
- **Hero card:** `--hero` with `--on-hero` text in both themes, wider than the others, carrying the sun disc, the lens chip, the hero figure, the gain pill and the source note (on-hero at 90%).
- **Hero chip:** `--on-hero` mixed 12% over `--hero`, white text.
- **Gain pill:** `--green-wash` with `--green`; `--red-wash` with `--red` for a loss; the percentage bold, the sign always shown.
- **Lens cards:** sheet, hairline, panel shadow, chip, figure, soft-ink note.
- **Lens chips by position:** the second lens `--sun-wash`/`--sun-ink`, the third `--iris-wash`/`--iris-ink`. From the fourth lens on, the chip is `--band` with `--ink` text and a leading 0.5rem dot in the series colour at the lens's position (wrapping over the series), so any number of lenses keeps a readable chip and a distinct colour.
- **Opening roll:** on the first board of a page load the figures roll from 86% to their value over 420 ms with a cubic ease-out; later boards and reduced-motion users see them settled.

### Navigation
- **Rail items:** 40px tall, 10px radius, soft ink with stroke icons; hover fills `--band`; the current page takes `--accent-wash` and accent text at 650.
- **Assistant entry:** always first, filled `--accent` with `--on-accent` text, carrying no icon but a 0.5rem `--sun` dot ringed 1.5px in `--on-accent` so its edge holds against the accent in dark. As the current page in the top bar it adds a 2px sheet plus 2px accent outer ring.
- **Top-bar tabs (below 64rem):** soft ink, a 3px accent underline on the current tab.

### Chips and tags
- **Tag:** fully round, label size 600, iris wash and ink by default; `alert` red, `warn`/`soft` amber, `ok`/`done` green, `suspended` transparent with a control-border ring. The word carries the meaning; the colour reinforces it.

### Inputs
Sheet background, 1px `--control-border`, 10px radius, 38px minimum height, 8px 12px padding. Hover darkens the border to soft ink; focus turns it accent and adds the global focus ring. Placeholders use soft ink at full opacity. Checkboxes and radios take the accent colour.

### Segmented control
A fully round `--band` track with 3px padding holding 2 to 8 equal options; a thumb in `--accent-wash` with a 1px inset accent edge slides to the pressed option over 200 ms. Options are label size at 550 in soft ink; the pressed option is accent at 650.

### Tables
`table.ledger`: a `--band` header band with rounded ends in label type, hairline row rules, a `--row-hover` wash on body rows, figures right-aligned in tabular numerals, totals closed by the double rule. Negatives use `--red`, gains `--green`.

### Notices and status
- **Notice:** a message in the page flow on `--accent-wash`, `--red-wash` for errors, `--green-wash` for success, radius on the trailing corners.
- **Demo banner:** full-width `--sun-wash` strip with `--sun-ink` label text above the shell.
- **Loading:** rounded `--band` bars pulsing opacity 0.45 to 1.
- **Empty state:** a dashed rule frame, centred, a spot illustration at 150px wide and the message as a Funnel Display headline.

### Charts
ECharts themed from tokens: series palette, sheet tooltips with hairline, 10px radius and the panel shadow; axes in control border with soft-ink 12px labels; gridlines in rule at 70% opacity; 2px lines with a 7px dot on hover only; bars capped at 32px wide. Treemaps show brokers as group tiles in their series colour with on-accent headers, and positions as tiles mixed 0.6 to 0.8 toward the sheet (spread evenly across a broker's positions), labelled in whichever of on-accent or ink reads at 4.5:1.

### Illustrations
Flat spot illustrations about 150 by 120: inline SVG components in `lib/components/art/` with a viewBox, `aria-hidden="true"` and `focusable="false"`, built from rounded rectangles, circles and short paths. `--accent` outlines and fills, `--sun` for the one highlighted object, `--iris` for small details, `--accent-wash` and `--sun-wash` as backing shapes. Strokes at most 3px; fills and strokes only `none` or `var(--token)`; no gradients, filters, patterns or people. They appear in empty Journal, Goals, Alerts and Allocation states, the assistant before its first message, the sandbox welcome and sign-in.

### Named Rules
**The Solid Hero Rule.** The lead lens is the only solid-colour card in the product, and its blue never changes with the theme.

**The Lens Order Rule.** Lenses take blue, sun and iris by position; the fourth and later lenses take a neutral chip and a series-coloured dot, never another tinted wash.

**The Readable Tile Rule.** A treemap position tile is mixed between 0.6 and 0.8 from its broker colour toward the sheet; below 0.6 dark-theme mid-tones lose a 4.5:1 label.

## Do's and Don'ts

### Do:
- **Do** read every colour from a token; in canvas code read it with `token()` from `charts.js`.
- **Do** keep the hero card `#2b55e6` with `#ffffff` text in both themes and its chip as white at 12% over the hero.
- **Do** colour lenses by position (blue, sun, iris) and give the fourth and later lenses a `--band` chip with `--ink` text and a series-colour dot at their position.
- **Do** assign series colours with `paletteFor` by declared order, so an id keeps its colour across sorts and filters.
- **Do** keep coral and green last in `--series`.
- **Do** tint treemap position tiles between 0.6 and 0.8 toward the sheet and pick their label with `labelFor`.
- **Do** put the sun dot, ringed in `--on-accent`, on the Assistant entry, and keep that entry first and filled.
- **Do** set figures in tabular numerals and let lens figures scale with their card (`cqi`) so amounts stay on one line.
- **Do** keep motion functional: colour feedback at 120 ms, state changes between 150 and 250 ms, and nothing animates under `prefers-reduced-motion`.
- **Do** add every new text or mark pairing to the contrast lists in `tests/tokens.test.js`.

### Don't:
- **Don't** write a hex, `rgb()`, `hsl()` or `oklch()` literal outside the two theme blocks of `app.css`.
- **Don't** use Martian Mono outside journal text, proposal detail and the second-factor key.
- **Don't** use green, red or amber for decoration, or a brand colour to signal gain or loss.
- **Don't** set white text on sun, or raw `--sun` as a line on a light sheet; use `--sun-mark`.
- **Don't** add a second shadow level or a shadow to anything inside a panel.
- **Don't** draw illustrations with gradients, filters, patterns, people, literal colours or strokes over 3px.
- **Don't** add celebratory motion; the board's one opening roll per page load is the only figure animation.
- **Don't** add coloured side stripes to new callouts or cards; tone notices with their wash.
