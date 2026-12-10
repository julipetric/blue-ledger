import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { translateIfKey } from '../src/lib/i18n.js';
import { configureFormat, points, ruleState, typeLabel, compact, pct, longDate } from '../src/lib/format.js';
import errors from '../src/lib/locales/en/errors.js';

const catalogs = {
	en: { 'a.b': 'English', 'a.only': 'Only English' },
	es: { 'a.b': 'Español' }
};

test('translateIfKey translates a key of the active locale', () => {
	assert.equal(translateIfKey(catalogs, 'es', 'a.b'), 'Español');
});

test('translateIfKey falls back to the English catalog for a key the locale lacks', () => {
	assert.equal(translateIfKey(catalogs, 'es', 'a.only'), 'Only English');
});

test('translateIfKey returns anything that is not a key unchanged', () => {
	assert.equal(translateIfKey(catalogs, 'es', 'Server said no'), 'Server said no');
	assert.equal(translateIfKey(catalogs, 'es', ''), '');
	assert.equal(translateIfKey(catalogs, 'es', null), null);
	assert.equal(translateIfKey(catalogs, 'es', 42), 42);
	assert.equal(translateIfKey(catalogs, 'es', 'toString'), 'toString');
});

test('every errors.* key written in the library modules exists in the catalog', () => {
	for (const file of ['transport', 'account.svelte', 'auth.svelte', 'settings.svelte', 'api']) {
		const source = readFileSync(new URL(`../src/lib/${file}.js`, import.meta.url), 'utf8');
		for (const [, key] of source.matchAll(/'(errors\.[A-Za-z]+)'/g)) assert.ok(key in errors, key);
	}
});

test('format helpers write English until configured, then follow the configured tags and words', () => {
	assert.equal(points(2.5), '+2.5 pts');
	assert.equal(ruleState({ state: 'alert' }).word, 'Over the cap');
	assert.equal(typeLabel(null, 'fixed_income'), 'Fixed income');
	assert.equal(compact(3_400_000), '3.4M');
	assert.equal(longDate('2026-11-30'), '30 Nov 2026');
	configureFormat({
		numberTag: () => 'es-AR',
		dateTag: () => 'es-AR',
		word: (key) => `<${key}>`
	});
	try {
		assert.equal(pct(12.3), '12,3%');
		assert.equal(points(2.5), '<format.points>');
		assert.equal(typeLabel(null, 'cash'), '<format.type.cash>');
		assert.equal(typeLabel(null, 'unknown_type'), 'Unknown type');
	} finally {
		configureFormat({
			numberTag: () => 'en-US',
			dateTag: () => 'en-GB',
			word: (key) => key
		});
	}
});
