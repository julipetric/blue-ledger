# Visual System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the frontend's colour, type, illustration and chart palette with the system in the spec, in both themes and both locales, without changing layout, behaviour or data.

**Architecture:** All colour lives in the two theme blocks of `frontend/src/lib/styles/app.css`; components and the ECharts theme read tokens only. A token contract test parses those blocks and checks names, values and contrast, and a lint test keeps colour literals and retired fonts out of components. Illustrations are small inline-SVG Svelte components painted with tokens, shown through the existing `Status` empty state.

**Tech Stack:** SvelteKit 2, Svelte 5 (runes), ECharts 5, `@fontsource-variable/*`, `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-10-visual-system-design.md` (reference sketch: `docs/superpowers/specs/assets/2026-12-10-visual-system-specimen.html`; direction brief: `.impeccable/surfaces/frontend-src-routes-layout-svelte.md`).

## Global Constraints

- Everything in English: code, comments, UI copy, commit messages. Every new UI string gets an `en` and an `es` entry; privacy and consent texts keep their exact statements.
- Comments document the code as it is and the reason for each rule; no history, no "replaces", no discarded alternatives.
- Token values are exactly the spec's tables; light and dark blocks define the same token names.
- No colour literal (`#hex`, `rgb(`, `hsl(`, `oklch(`) in `frontend/src` outside the two theme blocks of `app.css`, except computed colours in `charts.js` helpers.
- Contrast: 4.5:1 body text, 3:1 large text, control borders, focus rings and chart marks, in both themes.
- Fonts: Funnel Display (display), Hanken Grotesk (interface), Martian Mono (journal text, proposal beancount detail, the TOTP setup key). Newsreader removed.
- Shape: cards and popovers `16px`, controls `10px`, chips and tracks fully round; one shadow level.
- Motion stays at 150–250 ms state changes; no celebratory animation.
- Demo data only in screenshots and fixtures; run `uv run python scripts/privacy_guard.py` before every commit.
- Frontend tests run with `cd frontend && npm test`.
- `<impeccable>` stands for the Impeccable skill folder (`~/.claude/plugins/cache/impeccable/impeccable/<version>/skills/impeccable`).

## Review Focus

1. **A large figure at 360px** (an Argentine-preset value such as `$ 123.456.789,00` in the hero card) must stay inside the card: the hero figure scales with the card width. Pinned in Task 4, step 5.
2. **A portfolio with one lens, or four or more** must still lay out the lens row and give every lens a readable chip. Pinned by the `lensTone` tests in Task 4 and the review in Task 7.
3. **A negative gain since the first contribution** must show in the hero pill with its sign and the loss tone, not the gain tone. Pinned in Task 4, step 3.
4. **Treemap labels on every series colour** must stay readable in both themes (`labelOn` picks `--on-accent` or `--ink`). Pinned by the series-label contrast test in Task 1.
5. **Spanish titles in Funnel Display at 360px** (longest page titles in `es`) must wrap, not clip. Checked in Task 7's capture pass.

---

## File Structure

| File | Responsibility |
|---|---|
| `frontend/src/lib/contrast.js` (new) | Pure WCAG helpers: `channels`, `luminance`, `contrast`. Shared by `charts.js` and tests. |
| `frontend/tests/helpers/css-tokens.js` (new) | Test-only parser of the light and dark theme blocks of `app.css`. |
| `frontend/tests/tokens.test.js` (new) | Token contract: names, spec values, contrast pairs, series. |
| `frontend/tests/style-lint.test.js` (new) | No colour literals or retired fonts in `src`; Martian Mono only where allowed; illustrations hidden from assistive technology. |
| `frontend/src/lib/styles/app.css` | Token definitions, base type, radii, shared component styles. |
| `frontend/src/lib/charts.js` | ECharts theme from tokens; imports `contrast.js`. |
| `frontend/src/lib/lensTone.js` (new) | Lens chip colours by position. |
| `frontend/src/lib/components/LensBoard.svelte` | The lens row: solid hero card plus white lens cards. |
| `frontend/src/lib/components/art/*.svelte` (new) | Six spot illustrations. |
| `frontend/src/lib/components/Status.svelte` | Empty state gains an optional illustration. |
| `frontend/src/routes/+layout.svelte`, `frontend/static/favicon.svg` | Wordmark and favicon. |

---

### Task 1: Contrast helpers and the token contract test

**Files:**
- Create: `frontend/src/lib/contrast.js`
- Create: `frontend/tests/helpers/css-tokens.js`
- Create: `frontend/tests/tokens.test.js`
- Modify: `frontend/src/lib/charts.js:42-62` (move `channels`, `luminance`, `contrast` out; import them)

**Interfaces:**
- Produces: `contrast(a: string, b: string): number` and `luminance(color: string): number` from `$lib/contrast.js`, accepting `#rrggbb` and `rgb(r,g,b)`.
- Produces: `themeTokens(cssText: string): { light: Record<string,string>, dark: Record<string,string> }` from `tests/helpers/css-tokens.js`. `light` is the `:root, :root[data-theme='light']` block, `dark` the `:root[data-theme='dark']` block; values trimmed, `--series` kept as the raw comma list.

- [ ] **Step 1: Write the failing tests in `tests/tokens.test.js`**

Tests, reading `../src/lib/styles/app.css` through `themeTokens`:

- `both themes define the same tokens`: `Object.keys(light).sort()` deep-equals `Object.keys(dark).sort()`.
- `spec values`: for each row of the spec's Colour table, `light['--paper'] === '#f4f5f8'`, `dark['--paper'] === '#0d1220'`, and so on for `--sheet --band --row-hover --rule --control-border --ink --ink-soft --accent --accent-wash --on-accent --sun --sun-wash --sun-ink --iris --iris-wash --iris-ink --green --green-wash --red --red-wash --amber --amber-wash`. Also `--hero` is `#2b55e6` and `--on-hero` is `#ffffff` in both themes, and `--sun-mark` is `#b07d00` light / `#ffd25e` dark.
- `series`: `--series` split on commas equals the spec's light list and dark list, in order.
- `text pairs reach 4.5:1` in each theme: `ink`/`ink-soft` on `paper` and `sheet`; `accent` on `sheet` and `accent-wash`; `on-accent` on `accent`; `on-hero` on `hero`; `sun-ink` on `sun-wash`; `iris-ink` on `iris-wash`; `green`, `red`, `amber` on `sheet` and on their own `-wash`.
- `marks reach 3:1` in each theme: every series colour on `sheet`; `control-border` on `sheet`; `accent` on `paper` (focus ring); `sun-mark` on `sheet`.
- `series labels`: for every series colour `c`, `Math.max(contrast(onAccent, c), contrast(ink, c)) >= 4.5`.

- [ ] **Step 2: Run and see them fail**

Run: `cd frontend && node --test tests/tokens.test.js`
Expected: FAIL — `Cannot find module '../src/lib/contrast.js'`.

- [ ] **Step 3: Create `contrast.js` and `css-tokens.js`; make `charts.js` import from `contrast.js`**

`themeTokens` finds each block by its selector text and reads `--name: value;` declarations with a regex; it ignores comments.

- [ ] **Step 4: Run again**

Run: `cd frontend && node --test tests/tokens.test.js`
Expected: the module loads; `spec values`, `series` and some pair tests FAIL against the current palette (Task 2 makes them pass). `both themes define the same tokens` passes.

- [ ] **Step 5: Commit**

```bash
git add frontend/src/lib/contrast.js frontend/src/lib/charts.js frontend/tests/helpers/css-tokens.js frontend/tests/tokens.test.js
git commit -m "test(web): token contract for the visual system"
```

---

### Task 2: Palette, radii and chart theme

**Files:**
- Modify: `frontend/src/lib/styles/app.css` (theme blocks, radii, `.tag`, banner and control styles)
- Modify: `frontend/src/lib/charts.js` (`chartTheme`, `treemapLevels`)
- Modify: `frontend/src/routes/+layout.svelte`, `frontend/src/routes/assistant/+page.svelte` (banner tokens)
- Modify: `frontend/src/routes/settings/+page.svelte:138` (default bucket colour)
- Modify: every component using `--rule-strong`, `--board-*`, `--brand-*`, `--banner*`
- Create: `frontend/tests/style-lint.test.js`

**Interfaces:**
- Consumes: `themeTokens`, `contrast` (Task 1).
- Produces: the token names of the spec plus `--hero`, `--on-hero`, `--sun-mark`, `--series`, `--shadow-panel`, `--radius-panel: 16px`, `--radius-control: 10px`. Retired: `--board*`, `--brand*`, `--banner*`, `--rule-strong`, `--radius-board`.

- [ ] **Step 1: Write the failing lint tests in `tests/style-lint.test.js`**

Walk `src/` for `.svelte`, `.js`, `.css` files:

- `no colour literals outside the theme blocks`: no match of `/#[0-9a-fA-F]{3,8}\b|\b(rgba?|hsla?|oklch)\(/` in any file except `src/lib/styles/app.css` (where only lines inside the two theme blocks and `--shadow-panel` may match) and `src/lib/charts.js` and `src/lib/contrast.js` (computed colours and doc comments).
- `no retired tokens`: no `var(--board`, `var(--brand`, `var(--banner`, `var(--rule-strong` anywhere in `src`.

- [ ] **Step 2: Run and see them fail**

Run: `cd frontend && node --test tests/style-lint.test.js`
Expected: FAIL listing `settings/+page.svelte` (`#3b82f6`) and the files using retired tokens.

- [ ] **Step 3: Rewrite the theme blocks with the spec's values; migrate every usage**

Mapping: `--banner` → `--sun-wash`, `--banner-ink` → `--sun-ink`; `--rule-strong` → `--control-border` on controls and chart axes, `--rule` elsewhere; `--brand*` and `--board*` are rewritten in Tasks 4 and 6 (keep those two components compiling by switching them to `--hero` / `--on-hero` / `--accent` for now). The default bucket colour reads `seriesColors()[0]` from `$lib/charts.js`. Update the file's header comment to describe the new system.

- [ ] **Step 4: Run all tests**

Run: `cd frontend && npm test`
Expected: PASS, including `tokens.test.js` and `style-lint.test.js`.

- [ ] **Step 5: Look at it**

Run: `cd frontend && npx vite dev --port 5233 --strictPort` (background), then `"<impeccable>/scripts/impeccable" shot http://localhost:5233/holdings --viewport 1440x900 --full`.
Expected: treemap tiles, stacked area and bars in the new series colours with readable labels.

- [ ] **Step 6: Commit**

```bash
git add frontend/src frontend/tests/style-lint.test.js
git commit -m "feat(web): ledger blue, sun and iris palette in both themes"
```

---

### Task 3: Type

**Files:**
- Modify: `frontend/package.json` (add `@fontsource-variable/funnel-display`, remove `@fontsource-variable/newsreader`)
- Modify: `frontend/src/lib/styles/app.css` (imports, `--font-display`, `h1`/`h2` weights and tracking, remove `.serif`)
- Modify: components setting `font-family: var(--font-display)` or `var(--font-figure)` outside the allowed list
- Modify: `frontend/tests/style-lint.test.js`

**Interfaces:**
- Produces: `--font-display: 'Funnel Display Variable', system-ui, sans-serif`; `--font-figure` unchanged (Martian Mono).

- [ ] **Step 1: Add failing lint tests**

- `Newsreader is gone`: no `Newsreader` or `newsreader` in `src/` or `package.json`.
- `Martian Mono only for code`: `var(--font-figure)` appears only in `src/routes/journal/+page.svelte`, `src/lib/components/ConfirmCard.svelte`, `src/routes/assistant/+page.svelte`, `src/lib/components/SecondFactor.svelte`.

- [ ] **Step 2: Run and see them fail**

Run: `cd frontend && node --test tests/style-lint.test.js`
Expected: FAIL on `package.json`, `app.css` and `LensBoard.svelte`.

- [ ] **Step 3: Swap the packages and the display font**

Run: `cd frontend && npm install @fontsource-variable/funnel-display && npm uninstall @fontsource-variable/newsreader`. Import `@fontsource-variable/funnel-display/index.css`. Headings: display weight 700 for `h1` and figures, 650 for panel titles, tracking `-0.02em` to `-0.03em`. Every `.serif` use becomes `--font-display`.

- [ ] **Step 4: Run all tests**

Run: `cd frontend && npm test`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add frontend/package.json frontend/package-lock.json frontend/src frontend/tests/style-lint.test.js
git commit -m "feat(web): Funnel Display for titles and figures"
```

---

### Task 4: Lens row with the hero card

**Files:**
- Create: `frontend/src/lib/lensTone.js`
- Create: `frontend/tests/lensTone.test.js`
- Modify: `frontend/src/lib/components/LensBoard.svelte`
- Modify: `frontend/src/routes/+page.svelte:92`
- Modify: `frontend/src/lib/locales/en/home.js`, `frontend/src/lib/locales/es/home.js`

**Interfaces:**
- Consumes: tokens from Task 2, `--font-display` from Task 3, `signedPct` from `$lib/format.js`.
- Produces: `lensTone(index: number): { bg: string, fg: string }` returning CSS `var()` strings: 0 → `--accent-wash` / `--accent`, 1 → `--sun-wash` / `--sun-ink`, 2 → `--iris-wash` / `--iris-ink`, 3 and above → `--band` / `--ink-soft`.
- Produces: `LensBoard` props `{ totals, lenses, gainPct = null }`.

- [ ] **Step 1: Write failing tests in `tests/lensTone.test.js`**

`lensTone(0)` deep-equals `{ bg: 'var(--accent-wash)', fg: 'var(--accent)' }`; `lensTone(1)`, `lensTone(2)` as above; `lensTone(3)` and `lensTone(7)` both equal `{ bg: 'var(--band)', fg: 'var(--ink-soft)' }`.

- [ ] **Step 2: Run and see them fail**

Run: `cd frontend && node --test tests/lensTone.test.js`
Expected: FAIL — module not found.

- [ ] **Step 3: Implement `lensTone`; rebuild `LensBoard` as the spec's lens row**

The first lens is a solid `--hero` card with `--on-hero` text: a chip (white at 16% over the hero), the figure in `--font-display` 700, a pill with `signedPct(gainPct)` and the label `t('home.board.sinceFirst')` (`en`: "since the first contribution"; `es`: "desde el primer aporte"), then the lens note. The pill uses the gain tone for `gainPct >= 0` and the loss tone (`--red-wash` / `--red`) below zero, and is absent when `gainPct` is `null`. A `--sun` disc crops the top-right corner (`aria-hidden="true"`, a pseudo-element is fine). Other lenses are white cards with a `lensTone(i)` chip, the figure and the note. Desktop: one row, the hero 1.45fr and the rest 1fr each; below 48rem the cards stack. Keep the opening roll and its reduced-motion guard. `+page.svelte` passes `gainPct={summary.gain_pct}`.

- [ ] **Step 4: Run all tests**

Run: `cd frontend && npm test`
Expected: PASS (the i18n parity test covers the new key).

- [ ] **Step 5: Pin the large-figure case**

The hero card is a size container (`container-type: inline-size`); the figure is `font-size: clamp(2rem, 11cqi, 3.5rem)` and `white-space: nowrap`. Check with the Argentine preset (`presets/argentina/`) at 360px: `"<impeccable>/scripts/impeccable" shot http://localhost:5233/ --viewport 360x800`. Expected: the figure fits inside the card on one line.

- [ ] **Step 6: Commit**

```bash
git add frontend/src frontend/tests/lensTone.test.js
git commit -m "feat(web): lens row with a solid hero card"
```

---

### Task 5: Spot illustrations in empty states

**Files:**
- Create: `frontend/src/lib/components/art/LedgerArt.svelte`, `GoalArt.svelte`, `AlertsArt.svelte`, `AllocationArt.svelte`, `WelcomeArt.svelte`, `SignInArt.svelte`
- Modify: `frontend/src/lib/components/Status.svelte` (optional `art` prop)
- Modify: `frontend/src/routes/journal/+page.svelte:319`, `goals/+page.svelte:78`, `alerts/+page.svelte:92`, `allocation/+page.svelte:106`, `assistant/+page.svelte` (before the first message), `frontend/src/lib/components/Onboarding.svelte`, `frontend/src/routes/login/+page.svelte`
- Modify: `frontend/tests/style-lint.test.js`

**Interfaces:**
- Consumes: tokens from Task 2.
- Produces: `Status` props `{ state, message, art = null }`, where `art` is a component rendered above the message when `state === 'empty'`. Each art component takes no props and renders one `<svg>` about 150 × 120.

- [ ] **Step 1: Add a failing lint test**

`illustrations are decorative`: every file in `src/lib/components/art/` contains `aria-hidden="true"` on its root `<svg>` and `focusable="false"`. (The existing no-literal test already forces token colours.)

- [ ] **Step 2: Run and see it fail**

Run: `cd frontend && node --test tests/style-lint.test.js`
Expected: FAIL — the directory has no files (assert at least six).

- [ ] **Step 3: Draw the six illustrations and wire them in**

Follow the spec's Illustration section and the specimen page (`LedgerArt` and `GoalArt` are drawn there): rounded rectangles and circles, `--accent` outlines (3px at most) and fills, `--sun` for the one highlighted object, `--iris` for small details, washes as backing shapes; colours set through `fill="var(--…)"` / `stroke="var(--…)"`. Subjects: Ledger (journal, assistant), Goal (target), Alerts (bell with a check), Allocation (split ring), Welcome (open book with a sun bookmark, for the sandbox and onboarding), SignIn (key and ledger). Pages pass the matching `art`; the login page and onboarding render the art above their heading.

- [ ] **Step 4: Run all tests**

Run: `cd frontend && npm test`
Expected: PASS.

- [ ] **Step 5: Look at them in both themes**

Open the journal with an empty book (sandbox, "Start empty") and goals with no goals, in light and dark (theme button in the rail). Expected: each illustration reads in both themes; no shape vanishes against `--sheet`.

- [ ] **Step 6: Commit**

```bash
git add frontend/src frontend/tests/style-lint.test.js
git commit -m "feat(web): spot illustrations for empty states"
```

---

### Task 6: Wordmark and favicon

**Files:**
- Modify: `frontend/src/routes/+layout.svelte:135-345` (wordmark markup and styles)
- Modify: `frontend/static/favicon.svg`

**Interfaces:**
- Consumes: `--accent`, `--on-accent`, `--sun`, `--font-display`.

- [ ] **Step 1: Redraw the mark**

A 28px rounded `--accent` square (radius 8) with three horizontal ledger lines, the first two `--on-hero`, the last shorter and `--sun`; "Blue Ledger" beside it in `--font-display` 700. `favicon.svg` is the same square on its own with literal colours `#2b55e6`, `#ffffff`, `#ffc83d` (static files are outside the lint scope).

- [ ] **Step 2: Run all tests**

Run: `cd frontend && npm test`
Expected: PASS (`no retired tokens` now holds for the layout without the Task 2 stopgap).

- [ ] **Step 3: Commit**

```bash
git add frontend/src/routes/+layout.svelte frontend/static/favicon.svg
git commit -m "feat(web): wordmark and favicon in the new palette"
```

---

### Task 7: Review, finish and DESIGN.md

**Files:**
- Create: `.impeccable/review/*.png` (working captures, not committed)
- Create: `DESIGN.md`, `.impeccable/design.json`

- [ ] **Step 1: Capture every page**

Pages: `/`, `/holdings`, `/allocation`, `/alerts`, `/goals`, `/journal`, `/settings`, `/privacy`, `/assistant`, `/login`. Light: `"<impeccable>/scripts/impeccable" shot <url> --viewport 1440x900,360x800 --full --out .impeccable/review/light`. Dark and `es`: switch theme and language with the rail controls in Chrome and capture the same widths. Include a one-lens portfolio and the Argentine preset (four lenses) on the dashboard.
Expected: no clipping of Funnel Display titles in `es` at 360px; every lens chip readable; hero pill correct for a negative gain (edit a demo price in Settings to force one).

- [ ] **Step 2: Run the detector**

Run: `"<impeccable>/scripts/impeccable" detect --json --changed`
Expected: no unexplained findings; fix mechanical ones and recapture.

- [ ] **Step 3: Finish review**

Spawn `impeccable:impeccable-finish-reviewer` with the spec, the direction brief, the captures, the specimen as the reference, and `reference/craft-floor.md`. Act on its disposition (`fix` → one batch, recapture, verdict pass).

- [ ] **Step 4: Document**

Spawn `impeccable:impeccable-documenter` to write `DESIGN.md` and `.impeccable/design.json` from the built system (replacement world; no existing DESIGN.md).

- [ ] **Step 5: Verify and commit**

Run: `cd frontend && npm test && cd .. && uv run python scripts/privacy_guard.py`
Expected: PASS and `privacy-guard: OK`.

```bash
git add DESIGN.md .impeccable/design.json
git commit -m "docs: DESIGN.md for the visual system"
```

Attach the light and dark captures at 1440px and 360px to the pull request.
