import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

const SRC = new URL('../src/', import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, '$1');

/** Every .svelte, .js and .css file under src/, as [path relative to src with '/', text]. */
function sourceFiles(dir = SRC) {
	const out = [];
	for (const entry of readdirSync(dir, { withFileTypes: true })) {
		const path = join(dir, entry.name);
		if (entry.isDirectory()) out.push(...sourceFiles(path));
		else if (/\.(svelte|js|css)$/.test(entry.name)) {
			out.push([relative(SRC, path).split(sep).join('/'), readFileSync(path, 'utf8')]);
		}
	}
	return out;
}

const files = sourceFiles();

const COLOUR = /#[0-9a-fA-F]{3,8}\b|\b(rgba?|hsla?|oklch)\(/;

// charts.js, color.js, contrast.js and palette.js compute colours and document their formats; app.css
// defines them.
const COLOUR_EXEMPT = new Set(['lib/charts.js', 'lib/color.js', 'lib/contrast.js', 'lib/palette.js', 'lib/styles/app.css']);

/**
 * The lines of app.css that may hold a colour literal: those inside the two theme blocks (the
 * rules whose selector starts with `:root` and sets `color-scheme`), and the --shadow-panel
 * declarations.
 */
function cssColourViolations(css) {
	const bad = [];
	let inTheme = false;
	let block = [];
	let depth = 0;
	css.split('\n').forEach((line, i) => {
		if (depth === 0 && /^:root[^{]*\{/.test(line)) {
			block = [];
			inTheme = true;
		}
		if (inTheme) block.push([i + 1, line]);
		else if (COLOUR.test(line) && !/--shadow-panel:/.test(line)) bad.push(`app.css:${i + 1}`);
		depth += (line.match(/\{/g) ?? []).length - (line.match(/\}/g) ?? []).length;
		if (inTheme && depth === 0) {
			inTheme = false;
			// A :root block that sets no colour-scheme is not a theme block.
			if (!block.some(([, l]) => /color-scheme:/.test(l))) {
				for (const [n, l] of block) if (COLOUR.test(l) && !/--shadow-panel:/.test(l)) bad.push(`app.css:${n}`);
			}
		}
	});
	return bad;
}

test('no colour literals outside the theme blocks', () => {
	const found = [];
	for (const [path, text] of files) {
		if (path === 'lib/styles/app.css') found.push(...cssColourViolations(text));
		else if (!COLOUR_EXEMPT.has(path)) {
			text.split('\n').forEach((line, i) => {
				if (COLOUR.test(line)) found.push(`${path}:${i + 1}`);
			});
		}
	}
	assert.deepEqual(found, []);
});

test('removed colour tokens stay undefined', () => {
	const found = [];
	for (const [path, text] of files) {
		for (const m of text.matchAll(/var\(--(board|brand|banner|rule-strong)/g)) found.push(`${path}: ${m[0]}`);
		if (/--radius-board/.test(text)) found.push(`${path}: --radius-board`);
	}
	assert.deepEqual(found, []);
});

test('the display face is Funnel Display', () => {
	const found = [];
	for (const [path, text] of files) if (/newsreader/i.test(text)) found.push(path);
	if (/newsreader/i.test(readFileSync(new URL('../package.json', import.meta.url), 'utf8'))) {
		found.push('package.json');
	}
	assert.deepEqual(found, []);
});

// Every type-scale token has at least one consumer outside its own definition.
test('every type step is used', () => {
	const css = files.find(([path]) => path === 'lib/styles/app.css')[1];
	const unused = [];
	for (const [, name] of css.matchAll(/^\s*(--step-[a-z0-9-]+):/gm)) {
		const uses = files.reduce((n, [, text]) => n + (text.split(`var(${name})`).length - 1), 0);
		if (uses === 0) unused.push(name);
	}
	assert.deepEqual(unused, []);
});

// A bucket without a colour takes its position in the series palette, so a new bucket carries no
// colour of its own and the colour picker previews the palette of the active theme.
test('settings buckets take their colour from the active theme palette', () => {
	const page = files.find(([path]) => path === 'routes/settings/+page.svelte')[1];
	assert.doesNotMatch(page, /type: '', color:/);
	assert.match(page, /\$derived\(\(theme\.current, seriesColors\(\)\)\)/);
	assert.match(page, /paletteAt\(palette, bi\)/);
});

// Martian Mono is the code face: journal text, the beancount detail of a proposal, and the
// second-factor setup key.
const MONO_ALLOWED = new Set([
	'routes/journal/+page.svelte',
	'lib/components/ConfirmCard.svelte',
	'routes/assistant/+page.svelte',
	'lib/components/SecondFactor.svelte'
]);

test('Martian Mono only for code', () => {
	const found = [];
	for (const [path, text] of files) {
		if (!MONO_ALLOWED.has(path) && /var\(--font-figure\)/.test(text)) found.push(path);
	}
	assert.deepEqual(found, []);
});

const ART = files.filter(([path]) => /^lib\/components\/art\/[^/]+\.svelte$/.test(path));

test('illustrations are decorative', () => {
	assert.ok(ART.length >= 6, `expected at least six illustrations, found ${ART.length}`);
	const bad = [];
	for (const [path, text] of ART) {
		const root = text.match(/<svg\b[^>]*>/);
		if (!root || !/aria-hidden="true"/.test(root[0]) || !/focusable="false"/.test(root[0])) bad.push(path);
	}
	assert.deepEqual(bad, []);
});

// Illustrations are flat: a viewBox so they scale, strokes of at most 3px, colours only through
// tokens, and no gradients, filters or patterns.
test('illustrations are flat and scale', () => {
	const bad = [];
	for (const [path, text] of ART) {
		const root = text.match(/<svg\b[^>]*>/)?.[0] ?? '';
		if (!/\bviewBox="[^"]+"/.test(root)) bad.push(`${path}: no viewBox`);
		for (const m of text.matchAll(/stroke-width="([^"]*)"/g)) {
			const width = Number(m[1]);
			if (!(width <= 3)) bad.push(`${path}: stroke-width ${m[1]}`);
		}
		if (/gradient|<filter\b|\bfilter=|<pattern\b/i.test(text)) bad.push(`${path}: gradient, filter or pattern`);
		for (const m of text.matchAll(/\b(fill|stroke)="([^"]*)"/g)) {
			if (m[2] !== 'none' && !/^var\(--[a-z-]+\)$/.test(m[2])) bad.push(`${path}: ${m[1]}="${m[2]}"`);
		}
	}
	assert.deepEqual(bad, []);
});

// The wordmark square is --hero with two --on-hero ledger lines and a shorter --sun line; the
// favicon is the same square with literal colours (static files are not themed).
test('wordmark and favicon draw the ledger mark', () => {
	const layout = files.find(([path]) => path === 'routes/+layout.svelte')[1];
	const mark = layout.match(/<svg\b[^>]*>[\s\S]*?<\/svg>/)?.[0] ?? '';
	assert.match(mark, /aria-hidden="true"/);
	assert.match(mark, /viewBox="0 0 28 28"/);
	assert.match(mark, /rx="8"/);
	assert.equal((mark.match(/<rect\b/g) ?? []).length, 4, 'square plus three ledger lines');
	assert.match(layout, /\.wordmark rect\.square\s*\{[^}]*fill:\s*var\(--hero\)/);
	assert.match(layout, /\.wordmark rect\.line\s*\{[^}]*fill:\s*var\(--on-hero\)/);
	assert.match(layout, /\.wordmark rect\.short\s*\{[^}]*fill:\s*var\(--sun\)/);
	assert.match(layout, /\.wordmark\s*\{[^}]*font-weight:\s*700/);

	const favicon = readFileSync(new URL('../static/favicon.svg', import.meta.url), 'utf8');
	const fills = [...favicon.matchAll(/fill="(#[0-9a-fA-F]{6})"/g)].map((m) => m[1].toLowerCase());
	assert.deepEqual([...new Set(fills)].sort(), ['#2b55e6', '#ffc83d', '#ffffff']);
});
