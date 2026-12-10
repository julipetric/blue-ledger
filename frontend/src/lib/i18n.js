/**
 * Locale selection and message lookup. Pure functions with no framework state; the reactive
 * binding lives in i18n.svelte.js.
 *
 * Message keys are `<namespace>.<name>`: lowercase, dot-separated, with camelCase or kebab-case
 * allowed inside a segment (`common.language`, `holdings.col.unitPrice`). The namespace is the
 * file name under `locales/<locale>/` (`common.js` owns every `common.*` key). Each locale
 * file default-exports one flat object `{ 'ns.key': 'text' }`.
 *
 * Messages interpolate `{name}` placeholders from the params object. A plural message is
 * written as sibling keys `<key>.one` / `<key>.other` (plus `.zero`, `.two`, `.few`, `.many`
 * where the language needs them) and is selected by `params.count`.
 */

export const LOCALES = { en: 'English', es: 'Español' };
export const DEFAULT_LOCALE = 'en';

/** BCP-47 tags handed to Intl for number and date formatting. */
export const FORMAT_TAGS = { en: 'en-US', es: 'es-AR' };

/** BCP-47 tags for dates; English dates are written day first ("30 Nov 2026"). */
export const DATE_TAGS = { en: 'en-GB', es: 'es-AR' };

/** @param {unknown} value */
export function isLocale(value) {
	return typeof value === 'string' && Object.hasOwn(LOCALES, value);
}

/**
 * The locale to use: a stored valid choice wins; otherwise the first browser language whose
 * primary subtag is supported; otherwise the default.
 * @param {unknown} stored
 * @param {readonly string[] | null | undefined} navigatorLanguages
 * @returns {'en' | 'es'}
 */
export function pickLocale(stored, navigatorLanguages) {
	if (isLocale(stored)) return /** @type {'en' | 'es'} */ (stored);
	for (const tag of navigatorLanguages ?? []) {
		const primary = String(tag).split('-')[0].toLowerCase();
		if (isLocale(primary)) return /** @type {'en' | 'es'} */ (primary);
	}
	return DEFAULT_LOCALE;
}

/**
 * Whether `value` is a message key of the locale's catalog or of the English catalog.
 * @param {Record<string, Record<string, string>>} catalogs
 * @param {string} locale
 * @param {unknown} value
 * @returns {value is string}
 */
export function hasKey(catalogs, locale, value) {
	if (typeof value !== 'string') return false;
	const own = catalogs[locale] ?? {};
	const base = catalogs[DEFAULT_LOCALE] ?? {};
	return Object.hasOwn(own, value) || Object.hasOwn(base, value);
}

/**
 * Translates `value` when it is a message key; any other value (server-provided text, empty
 * values, non-strings) is returned unchanged.
 * @template T
 * @param {Record<string, Record<string, string>>} catalogs
 * @param {string} locale
 * @param {T} value
 * @returns {T | string}
 */
export function translateIfKey(catalogs, locale, value) {
	return hasKey(catalogs, locale, value) ? translate(catalogs, locale, value) : value;
}

/**
 * Looks `key` up in the locale's catalog, then in the English catalog, then falls back to the
 * key itself, and fills in the placeholders.
 * @param {Record<string, Record<string, string>>} catalogs flat catalog per locale
 * @param {string} locale
 * @param {string} key
 * @param {Record<string, unknown>} [params]
 * @returns {string}
 */
export function translate(catalogs, locale, key, params) {
	const own = catalogs[locale] ?? {};
	const base = catalogs[DEFAULT_LOCALE] ?? {};
	let template;
	if (params && typeof params.count === 'number') {
		const category = new Intl.PluralRules(locale).select(params.count);
		template = own[`${key}.${category}`] ?? own[`${key}.other`];
		template ??= base[`${key}.${category}`] ?? base[`${key}.other`];
	}
	template ??= own[key] ?? base[key] ?? key;
	if (!params) return template;
	return template.replace(/\{(\w+)\}/g, (placeholder, name) =>
		Object.hasOwn(params, name) ? String(params[name]) : placeholder
	);
}
