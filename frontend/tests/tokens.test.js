import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const { themeTokens } = await import('./helpers/css-tokens.js');
const { contrast } = await import('../src/lib/contrast.js');
const { mix, labelFor, tileMix, TILE_MIX } = await import('../src/lib/palette.js');

const css = readFileSync(new URL('../src/lib/styles/app.css', import.meta.url), 'utf8');
const { light, dark } = themeTokens(css);
const themes = { light, dark };

// The palette the theme blocks of app.css must define, as [token, light, dark] rows
// (docs/superpowers/specs/2026-12-10-visual-system-design.md, "Colour").
const PALETTE = [
	['--paper', '#f4f5f8', '#0d1220'],
	['--sheet', '#ffffff', '#151c2e'],
	['--band', '#eef0f4', '#1b2338'],
	['--row-hover', '#f7f8fb', '#19213a'],
	['--rule', '#e3e6ec', '#263049'],
	['--control-border', '#8a93a6', '#5d6987'],
	['--ink', '#0f1729', '#e8ecf5'],
	['--ink-soft', '#5a6377', '#9aa5bd'],
	['--accent', '#2b55e6', '#86a2ff'],
	['--accent-wash', '#eef1ff', '#1c2650'],
	['--on-accent', '#ffffff', '#0d1220'],
	['--sun', '#ffc83d', '#ffd25e'],
	['--sun-wash', '#fff4cc', '#3a3014'],
	['--sun-ink', '#6b4e00', '#ffe08f'],
	['--iris', '#6e4ff0', '#a993ff'],
	['--iris-wash', '#f1edff', '#261f4d'],
	['--iris-ink', '#5b3fd0', '#c4b5ff'],
	['--green', '#0f7a53', '#4fd19b'],
	['--green-wash', '#e2f5ec', '#173a30'],
	['--red', '#c0352a', '#ff8a7a'],
	['--red-wash', '#fdebe8', '#3d1f24'],
	['--amber', '#955a00', '#f2b84b'],
	['--amber-wash', '#fdf1dc', '#3a2e14'],
	// The hero card keeps one colour pair in both themes; the sun mark is the sun colour
	// readable as a line or mark on the sheet.
	['--hero', '#2b55e6', '#2b55e6'],
	['--on-hero', '#ffffff', '#ffffff'],
	['--sun-mark', '#b07d00', '#ffd25e']
];

const SERIES = {
	light: ['#2b55e6', '#b07d00', '#6e4ff0', '#0d8284', '#d9572f', '#c2418a', '#2b8455', '#5a6377'],
	dark: ['#86a2ff', '#ffd25e', '#a993ff', '#4cc9c9', '#ff9a73', '#f08cc4', '#6fd39a', '#9aa5bd']
};

const seriesOf = (theme) =>
	themes[theme]['--series']
		.split(',')
		.map((c) => c.trim())
		.filter(Boolean);

// Contrast pairs as [foreground, background]. Text pairs reach 4.5:1, marks reach 3:1.
const TEXT_PAIRS = [
	['--ink', '--paper'],
	['--ink', '--sheet'],
	['--ink-soft', '--paper'],
	['--ink-soft', '--sheet'],
	['--accent', '--sheet'],
	['--accent', '--accent-wash'],
	['--on-accent', '--accent'],
	['--on-hero', '--hero'],
	['--sun-ink', '--sun-wash'],
	['--iris-ink', '--iris-wash'],
	['--green', '--sheet'],
	['--green', '--green-wash'],
	['--red', '--sheet'],
	['--red', '--red-wash'],
	['--amber', '--sheet'],
	['--amber', '--amber-wash']
];

const MARK_PAIRS = [
	['--control-border', '--sheet'],
	['--accent', '--paper'],
	['--sun-mark', '--sheet']
];

const ratio = (theme, fg, bg) => {
	for (const name of [fg, bg]) assert.ok(themes[theme][name], `${theme} defines ${name}`);
	return contrast(themes[theme][fg], themes[theme][bg]);
};

test('both themes define the same tokens', () => {
	assert.deepEqual(Object.keys(light).sort(), Object.keys(dark).sort());
});

for (const theme of ['light', 'dark']) {
	const column = theme === 'light' ? 1 : 2;

	test(`spec values (${theme})`, () => {
		for (const row of PALETTE) assert.equal(themes[theme][row[0]], row[column], `${theme} ${row[0]}`);
	});

	test(`series (${theme})`, () => {
		assert.deepEqual(seriesOf(theme), SERIES[theme]);
	});

	test(`text pairs reach 4.5:1 (${theme})`, () => {
		for (const [fg, bg] of TEXT_PAIRS) {
			const r = ratio(theme, fg, bg);
			assert.ok(r >= 4.5, `${theme} ${fg} on ${bg} is ${r.toFixed(2)}:1`);
		}
	});

	test(`marks reach 3:1 (${theme})`, () => {
		for (const [fg, bg] of MARK_PAIRS) {
			const r = ratio(theme, fg, bg);
			assert.ok(r >= 3, `${theme} ${fg} on ${bg} is ${r.toFixed(2)}:1`);
		}
		for (const c of seriesOf(theme)) {
			const r = contrast(c, themes[theme]['--sheet']);
			assert.ok(r >= 3, `${theme} series ${c} on --sheet is ${r.toFixed(2)}:1`);
		}
	});

	test(`series labels (${theme})`, () => {
		const { '--on-accent': onAccent, '--ink': ink } = themes[theme];
		for (const c of seriesOf(theme)) {
			const best = Math.max(contrast(onAccent, c), contrast(ink, c));
			assert.ok(best >= 4.5, `${theme} label on series ${c} is ${best.toFixed(2)}:1`);
		}
	});

	// Treemap positions are tinted from their broker colour toward the sheet by a fraction in
	// TILE_MIX; whichever label colour labelFor picks must read on every such tile.
	test(`treemap position labels reach 4.5:1 on every tile tint (${theme})`, () => {
		const { '--on-accent': onAccent, '--ink': ink, '--sheet': sheet } = themes[theme];
		const fractions = new Set();
		const [lo, hi] = TILE_MIX;
		for (let k = 0; k <= 50; k++) fractions.add(lo + ((hi - lo) * k) / 50);
		for (let n = 1; n <= 12; n++) for (let j = 0; j < n; j++) fractions.add(tileMix(j, n));
		for (const c of seriesOf(theme)) {
			for (const f of fractions) {
				const tile = mix(c, sheet, f);
				const r = contrast(labelFor(tile, onAccent, ink), tile);
				assert.ok(r >= 4.5, `${theme} label on ${c} mixed ${f.toFixed(3)} toward sheet (${tile}) is ${r.toFixed(2)}:1`);
			}
		}
	});
}
