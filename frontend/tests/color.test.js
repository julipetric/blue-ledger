import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { parseColor } from '../src/lib/color.js';
import { themeTokens } from './helpers/css-tokens.js';

test('parseColor reads #rgb, #rgba, #rrggbb and #rrggbbaa; alpha is ignored', () => {
	assert.deepEqual(parseColor('#fff'), [255, 255, 255]);
	assert.deepEqual(parseColor('#2b5'), [34, 187, 85]);
	assert.deepEqual(parseColor('#2b58'), [34, 187, 85]);
	assert.deepEqual(parseColor('#22bb55'), [34, 187, 85]);
	assert.deepEqual(parseColor('#22BB5580'), [34, 187, 85]);
});

test('parseColor reads rgb() and rgba() in comma and space syntax', () => {
	assert.deepEqual(parseColor('rgb(34,187,85)'), [34, 187, 85]);
	assert.deepEqual(parseColor('rgb(34, 187, 85)'), [34, 187, 85]);
	assert.deepEqual(parseColor('rgb(34 187 85)'), [34, 187, 85]);
	assert.deepEqual(parseColor('rgba(34, 187, 85, 0.5)'), [34, 187, 85]);
	assert.deepEqual(parseColor('rgb(34 187 85 / 50%)'), [34, 187, 85]);
});

test('parseColor tolerates surrounding whitespace', () => {
	assert.deepEqual(parseColor('  #fff \n'), [255, 255, 255]);
});

test('parseColor rejects what it cannot read', () => {
	for (const bad of ['', 'red', '#ff', '#fffff', '#fffffffff', '#ggg', 'rgb(1 2)']) {
		assert.throws(() => parseColor(bad), /colour/, bad);
	}
});

// A CSS minifier writes `#aabbcc` as `#abc` (and `#aabbccdd` as `#abcd`) when every pair repeats
// a digit. The theme tokens are read back through getComputedStyle, so each of them must give
// the same channels in that form.
const minify = (hex) => {
	const m = /^#([0-9a-f])\1([0-9a-f])\2([0-9a-f])\3$/i.exec(hex);
	return m ? `#${m[1]}${m[2]}${m[3]}` : hex;
};

const css = readFileSync(new URL('../src/lib/styles/app.css', import.meta.url), 'utf8');
const { light, dark } = themeTokens(css);

for (const [theme, tokens] of Object.entries({ light, dark })) {
	test(`every colour token of the ${theme} block parses the same when minified`, () => {
		let shortened = 0;
		for (const [name, value] of Object.entries(tokens)) {
			const colours = name === '--series' ? value.split(',').map((c) => c.trim()) : [value];
			for (const colour of colours) {
				if (!colour.startsWith('#')) continue;
				const short = minify(colour);
				if (short !== colour) shortened++;
				assert.deepEqual(parseColor(short), parseColor(colour), `${theme} ${name}: ${short}`);
			}
		}
		assert.ok(shortened > 0, `${theme} has at least one token a minifier shortens`);
	});
}
