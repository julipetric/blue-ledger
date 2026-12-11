import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mix, paletteAt, paletteIndex, paletteFor } from '../src/lib/palette.js';

const PALETTE = ['a', 'b', 'c', 'd', 'e', 'f', 'g', 'h'];

test('paletteAt wraps over the palette length', () => {
	assert.equal(paletteAt(PALETTE, 0), 'a');
	assert.equal(paletteAt(PALETTE, 7), 'h');
	assert.equal(paletteAt(PALETTE, 8), 'a');
	assert.equal(paletteAt(PALETTE, 11), 'd');
	assert.equal(paletteAt(PALETTE, 19), 'd');
});

test('paletteAt of an empty palette is null', () => {
	assert.equal(paletteAt([], 3), null);
});

test('paletteIndex follows the declared order, then the remaining ids in their own order', () => {
	const declared = ['x', 'y', 'z'];
	assert.equal(paletteIndex(declared, 'x'), 0);
	assert.equal(paletteIndex(declared, 'z'), 2);
	assert.equal(paletteIndex(declared, 'w', ['z', 'w', 'v']), 3);
	assert.equal(paletteIndex(declared, 'v', ['z', 'w', 'v']), 4);
});

test('paletteIndex does not depend on the order the ids are visited in', () => {
	const declared = ['x', 'y', 'z'];
	const rest = ['q', 'p'];
	const expected = { x: 0, y: 1, z: 2, q: 3, p: 4 };
	for (const visit of [['z', 'q', 'x', 'p', 'y'], ['p', 'y', 'x', 'q', 'z']]) {
		for (const id of visit) assert.equal(paletteIndex(declared, id, rest), expected[id]);
	}
});

test('paletteFor combines the index with the wrap', () => {
	const declared = ['x', 'y', 'z'];
	assert.equal(paletteFor(PALETTE, declared, 'y'), 'b');
	assert.equal(paletteFor(PALETTE, declared, 'late', ['late']), 'd');
	const many = Array.from({ length: 10 }, (_, i) => `id${i}`);
	assert.equal(paletteFor(PALETTE, many, 'id9'), 'b');
});

test('mix reads short hex colours as the long forms', () => {
	assert.equal(mix('#fff', '#000', 0.5), mix('#ffffff', '#000000', 0.5));
	assert.equal(mix('#fff', '#000', 0.5), 'rgb(128,128,128)');
	assert.equal(mix('#2b5', '#fff', 0.25), mix('#22bb55', '#ffffff', 0.25));
});

test('mix reads rgb() colours in comma and space syntax', () => {
	assert.equal(mix('rgb(255 255 255)', 'rgb(0, 0, 0)', 0.5), 'rgb(128,128,128)');
	assert.equal(mix('rgb(255,255,255)', '#000', 0.5), 'rgb(128,128,128)');
});
