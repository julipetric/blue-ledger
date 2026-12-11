import { test } from 'node:test';
import assert from 'node:assert/strict';
import { lensTone } from '../src/lib/lensTone.js';

test('the first three lenses take the blue, sun and iris chips', () => {
	assert.deepEqual(lensTone(0), { bg: 'var(--accent-wash)', fg: 'var(--accent)' });
	assert.deepEqual(lensTone(1), { bg: 'var(--sun-wash)', fg: 'var(--sun-ink)' });
	assert.deepEqual(lensTone(2), { bg: 'var(--iris-wash)', fg: 'var(--iris-ink)' });
});

test('every lens from the fourth on keeps the band chip and carries its series position as a dot', () => {
	assert.deepEqual(lensTone(3), { bg: 'var(--band)', fg: 'var(--ink)', dot: 3 });
	assert.deepEqual(lensTone(4), { bg: 'var(--band)', fg: 'var(--ink)', dot: 4 });
	assert.deepEqual(lensTone(7), { bg: 'var(--band)', fg: 'var(--ink)', dot: 7 });
});

test('the first three lenses carry no dot', () => {
	for (const i of [0, 1, 2]) assert.equal('dot' in lensTone(i), false);
});
