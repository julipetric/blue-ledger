import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync } from 'node:fs';
import { pathToFileURL } from 'node:url';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { pickLocale, translate, LOCALES, DEFAULT_LOCALE } from '../src/lib/i18n.js';

test('pickLocale: a stored valid value wins over the browser', () => {
	assert.equal(pickLocale('es', ['en-US']), 'es');
	assert.equal(pickLocale('en', ['es-AR']), 'en');
});

test('pickLocale: an invalid stored value falls through to the browser languages', () => {
	assert.equal(pickLocale('fr', ['es-AR', 'en']), 'es');
	assert.equal(pickLocale(null, ['de-DE', 'ES', 'en']), 'es');
});

test('pickLocale: defaults when nothing matches', () => {
	assert.equal(pickLocale(null, ['de', 'fr-CA']), DEFAULT_LOCALE);
	assert.equal(pickLocale(undefined, undefined), DEFAULT_LOCALE);
	assert.equal(pickLocale('toString', []), DEFAULT_LOCALE);
});

const catalogs = {
	en: {
		'a.only': 'English only',
		'a.both': 'English both',
		'a.hello': 'Hello {name}, {missing}',
		'a.items.one': '{count} item',
		'a.items.other': '{count} items',
		'a.plain': 'plain {count}'
	},
	es: {
		'a.both': 'Español ambos',
		'a.items.one': '{count} elemento',
		'a.items.other': '{count} elementos'
	}
};

test('translate: locale, then English, then the key', () => {
	assert.equal(translate(catalogs, 'es', 'a.both'), 'Español ambos');
	assert.equal(translate(catalogs, 'es', 'a.only'), 'English only');
	assert.equal(translate(catalogs, 'es', 'a.nowhere'), 'a.nowhere');
});

test('translate: interpolates and leaves unknown placeholders', () => {
	assert.equal(translate(catalogs, 'en', 'a.hello', { name: 'Ana' }), 'Hello Ana, {missing}');
});

test('translate: plural forms by count', () => {
	assert.equal(translate(catalogs, 'en', 'a.items', { count: 1 }), '1 item');
	assert.equal(translate(catalogs, 'en', 'a.items', { count: 3 }), '3 items');
	assert.equal(translate(catalogs, 'es', 'a.items', { count: 1 }), '1 elemento');
	assert.equal(translate(catalogs, 'es', 'a.items', { count: 0 }), '0 elementos');
});

test('translate: a count without plural forms uses the plain key', () => {
	assert.equal(translate(catalogs, 'en', 'a.plain', { count: 2 }), 'plain 2');
});

test('translate: a count of zero takes the category the locale assigns it', () => {
	const c = { en: { 'n.one': 'one', 'n.other': 'many' } };
	assert.equal(translate(c, 'en', 'n', { count: 0 }), 'many');
});

const localesDir = join(fileURLToPath(new URL('../src/lib/locales/', import.meta.url)));

async function keysOf(locale, file) {
	const mod = await import(pathToFileURL(join(localesDir, locale, file)).href);
	return Object.keys(mod.default).sort();
}

test('locale catalogs: every namespace exists in every locale with the same keys', async () => {
	const files = (locale) => readdirSync(join(localesDir, locale)).filter((f) => f.endsWith('.js')).sort();
	const reference = files(DEFAULT_LOCALE);
	assert.ok(reference.length > 0);
	for (const locale of Object.keys(LOCALES)) {
		assert.deepEqual(files(locale), reference, `${locale} has the same namespace files as ${DEFAULT_LOCALE}`);
		for (const file of reference) {
			assert.deepEqual(await keysOf(locale, file), await keysOf(DEFAULT_LOCALE, file), `${locale}/${file}`);
		}
	}
});
