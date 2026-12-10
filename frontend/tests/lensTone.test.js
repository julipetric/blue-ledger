import { test } from 'node:test';
import assert from 'node:assert/strict';
import { lensTone } from '../src/lib/lensTone.js';

test('the first three lenses take the blue, sun and iris chips', () => {
	assert.deepEqual(lensTone(0), { bg: 'var(--accent-wash)', fg: 'var(--accent)' });
	assert.deepEqual(lensTone(1), { bg: 'var(--sun-wash)', fg: 'var(--sun-ink)' });
	assert.deepEqual(lensTone(2), { bg: 'var(--iris-wash)', fg: 'var(--iris-ink)' });
});

test('every lens from the fourth on takes the neutral chip', () => {
	const neutral = { bg: 'var(--band)', fg: 'var(--ink-soft)' };
	assert.deepEqual(lensTone(3), neutral);
	assert.deepEqual(lensTone(7), neutral);
});
