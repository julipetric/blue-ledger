import { test } from 'node:test';
import assert from 'node:assert/strict';

const { default: catalog } = await import('../src/lib/locales/en/format.js');
const { RETENTION_OPTIONS, activityTime } = await import('../src/lib/privacy.js');

test('the retention options are the three values the server accepts, in order', () => {
	assert.deepEqual(
		RETENTION_OPTIONS.map((o) => o.value),
		['none', '30d', 'forever']
	);
	for (const option of RETENTION_OPTIONS) {
		assert.ok(option.label in catalog);
		assert.ok(catalog[option.rule].endsWith('.'));
	}
});

test('an activity time is written in the given locale, date and time', () => {
	const at = '2026-12-09T15:04:00+00:00';
	const us = activityTime(at, 'en-US');
	const de = activityTime(at, 'de-DE');
	assert.notEqual(us, de);
	assert.match(us, /2026/);
	assert.match(de, /2026/);
});

test('a value that is not a time is shown as it was stored', () => {
	assert.equal(activityTime('not a time', 'en-US'), 'not a time');
	assert.equal(activityTime(null, 'en-US'), '');
});
