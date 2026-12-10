/**
 * The reader's UI language, mirrored on <html lang>.
 *
 * Catalogs are every `locales/<locale>/*.js` file merged into one flat object per locale, so a
 * new namespace file is picked up without registering it anywhere. `t()` reads `i18n.locale`,
 * so any component or derived value that calls it re-renders when the language changes.
 */

import {
	DEFAULT_LOCALE,
	DATE_TAGS,
	FORMAT_TAGS,
	isLocale,
	pickLocale,
	translate,
	translateIfKey
} from './i18n.js';
import { configureFormat } from './format.js';

export const i18n = $state({ locale: DEFAULT_LOCALE });

/** @param {Record<string, Record<string, string>>} modules */
function merge(modules) {
	return Object.assign({}, ...Object.values(modules));
}

const catalogs = {
	en: merge(import.meta.glob('./locales/en/*.js', { eager: true, import: 'default' })),
	es: merge(import.meta.glob('./locales/es/*.js', { eager: true, import: 'default' }))
};

/**
 * @param {string} key `<namespace>.<name>`
 * @param {Record<string, unknown>} [params] placeholder values; `count` selects a plural form
 */
export function t(key, params) {
	return translate(catalogs, i18n.locale, key, params);
}

/**
 * Translates `value` when it is a catalog key; text from the server and any other value pass
 * through unchanged. Used where a message may be either a key or server-provided text.
 * @template T
 * @param {T} value
 * @returns {T | string}
 */
export function tm(value) {
	return translateIfKey(catalogs, i18n.locale, value);
}

configureFormat({
	numberTag: () => formatLocale(),
	dateTag: () => DATE_TAGS[i18n.locale] ?? DATE_TAGS[DEFAULT_LOCALE],
	word: (key, params) => t(key, params)
});

/** The BCP-47 tag for Intl number and date formatting in the current language. */
export function formatLocale() {
	return FORMAT_TAGS[i18n.locale] ?? FORMAT_TAGS[DEFAULT_LOCALE];
}

/** Reads the stored choice, or the browser languages when nothing is stored. */
export function initLocale() {
	let stored = null;
	try {
		stored = localStorage.getItem('locale');
	} catch {
		// Storage can be unavailable (private mode); the language then follows the browser.
	}
	apply(pickLocale(stored, navigator.languages ?? [navigator.language]));
}

/** @param {string} locale */
export function setLocale(locale) {
	if (!isLocale(locale)) return;
	apply(/** @type {'en' | 'es'} */ (locale));
	try {
		localStorage.setItem('locale', locale);
	} catch {
		// Storage can be unavailable (private mode); the choice then lasts for the visit.
	}
}

/** @param {'en' | 'es'} locale */
function apply(locale) {
	i18n.locale = locale;
	document.documentElement.lang = locale;
}
