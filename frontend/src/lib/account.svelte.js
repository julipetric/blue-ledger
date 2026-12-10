/**
 * The signed-in account and its portfolio, read and written through `/api/me`.
 *
 * `account` is what `GET /api/me` says: the user, the book's version and kind (null while the
 * account has none), and the preferences. A sandbox, the throwaway account of a visitor, is an
 * account like any other; the server gives it the demo book on its first read. Every number the
 * pages show is computed on the server from the book; nothing about a book is kept in this
 * browser.
 *
 * The functions here send requests through the helpers `configureAccount` receives, so the
 * module has no dependency on the browser session (auth.svelte.js wires it to the sign-in
 * client):
 * - `json(path, {method, json})` sends an authenticated request and resolves to the parsed
 *   answer (null for 204), or rejects with an `ApiError`;
 * - `request(path, init)` sends an authenticated request and resolves to the raw `Response`,
 *   for answers that are read as a stream;
 * - `signOut(scope)` ends the session (`'global'` ends every device's, `'local'` this one's);
 * - `signInAnonymously()` starts the session of a sandbox.
 */

import {
	ACCOUNTS_NOT_CONFIGURED,
	ACCOUNTS_UNAVAILABLE,
	ApiError,
	DELETION_NOT_CONFIGURED_CODE,
	messagesOf
} from './transport.js';
import { invalidateViews } from './revision.svelte.js';

export { ApiError, messagesOf };

export const account = $state({
	/** `refresh()` has read the account at least once since the session began. */
	ready: false,
	/** `{id, email, sandbox}` */
	user: null,
	/** `{version, kind}`, or null while the account has no book. */
	book: null,
	/** `{assistant_enabled, retention, consent_version, consented_at, sandbox, last_used_at}` */
	preferences: null,
	/** True once the account could not be read (503) or the server said accounts are not configured: signed-in routes are off and the app shows the demo. */
	unavailable: false
});

/** Shown when a write names a book version that is no longer the stored one. */
export const BOOK_CHANGED = 'The portfolio changed since this entry was prepared. Check it again.';

/** What the confirmation of an account deletion has to say. */
export const DELETE_CONFIRMATION = 'DELETE';

/** Shown when the server could not finish deleting the account; repeating the request finishes it. */
export const DELETION_INCOMPLETE = 'The account could not be deleted completely. Try again to finish.';

/** @type {{json: Function, request: Function, signOut: Function, signInAnonymously: Function} | null} */
let helpers = null;

/**
 * Supplies the request and session helpers.
 * @param {{json: Function, request: Function, signOut: Function, signInAnonymously: Function}} given
 */
export function configureAccount(given) {
	helpers = given;
}

/** @type {Set<() => void>} */
const clearListeners = new Set();

/** Calls `fn()` whenever the account is forgotten. Returns the unsubscribe function. */
export function onAccountCleared(fn) {
	clearListeners.add(fn);
	return () => clearListeners.delete(fn);
}

/** Forgets what was read: no user, no book. Whatever was derived from the account is told to go too. */
export function clearAccount() {
	account.ready = false;
	account.user = null;
	account.book = null;
	account.preferences = null;
	account.unavailable = false;
	for (const fn of clearListeners) fn();
}

function need() {
	if (!helpers) throw new ApiError(0, ['Accounts are not available on this server.']);
	return helpers;
}

/** Turns the signed-in routes off for this session: the pages show the demo portfolio. */
function goUnavailable() {
	account.unavailable = true;
	invalidateViews({ remount: true });
}

/**
 * A request to `/api/me/...`. Only the answer that says accounts are not configured turns the
 * signed-in routes off; any other failure belongs to the request that met it.
 */
async function call(path, options) {
	try {
		return await need().json(path, options);
	} catch (e) {
		if (e instanceof ApiError && e.code === ACCOUNTS_NOT_CONFIGURED) goUnavailable();
		throw e;
	}
}

/**
 * Reads `GET /api/me` into `account`. Rejects with an `ApiError` and leaves `account` as it
 * was when the read fails: a failed read says nothing about whether a book exists.
 */
export async function refresh() {
	let me;
	try {
		me = await call('/api/me');
	} catch (e) {
		// The account cannot be read: whatever the reason, the pages show the demo.
		if (e instanceof ApiError && e.status === 503) {
			if (!account.unavailable) goUnavailable();
			throw new ApiError(503, [ACCOUNTS_UNAVAILABLE], e.code);
		}
		throw e;
	}
	if (!me || typeof me !== 'object' || typeof me.user?.id !== 'string') {
		throw new ApiError(502, ['Could not reach the server. Try again.']);
	}
	account.user = me.user;
	account.book = me.book ?? null;
	account.preferences = me.preferences ?? null;
	account.unavailable = false;
	account.ready = true;
	return account;
}

let loading = null;

/**
 * Reads the account unless it is already read, and shares one read among concurrent callers.
 * A read the server counts (a sandbox's first one is) is therefore made once however many
 * parts of the app ask for the account at the same moment. Rejects as `refresh` does.
 */
export function ensureLoaded() {
	if (loading) return loading;
	if (account.ready) return Promise.resolve(account);
	const mine = refresh().finally(() => {
		if (loading === mine) loading = null;
	});
	loading = mine;
	return mine;
}

/**
 * An authenticated request whose answer is read as a stream (the assistant's events).
 * @param {string} path
 * @param {RequestInit} [init]
 * @returns {Promise<Response>}
 */
export const stream = (path, init = {}) => need().request(path, init);

/** Every view of the book, computed with its settings. */
export const views = () => call('/api/me/views');

/**
 * One page of the book's transactions, newest first.
 * @param {{limit?: number, before?: number | null, account?: string | null}} [q]
 * @returns {Promise<{items: any[], next: number | null}>}
 */
export function transactions({ limit = 50, before = null, account: prefix = null } = {}) {
	const query = new URLSearchParams({ limit: String(limit) });
	if (before != null) query.set('before', String(before));
	if (prefix) query.set('account', prefix);
	return call(`/api/me/transactions?${query}`);
}

/**
 * What the book would say about `draft`, without writing anything.
 * @param {string} draft beancount text
 * @returns {Promise<{errors: string[], entry: string, summary: {kind: string, title: string, lines: string[]} | null}>}
 */
export const checkDraft = (draft) => call('/api/me/drafts/check', { method: 'POST', json: { draft } });

/**
 * Appends `draft` to the book it was prepared against. A 409 means the book changed since:
 * the error then carries `BOOK_CHANGED`.
 * @param {string} draft beancount text
 * @returns {Promise<{version: number}>}
 */
export async function recordDraft(draft) {
	if (!account.book) throw new ApiError(404, ['Set up your portfolio first.']);
	const base_version = account.book.version;
	let saved;
	try {
		saved = await call('/api/me/drafts', { method: 'POST', json: { draft, base_version } });
	} catch (e) {
		if (e instanceof ApiError && e.status === 409) throw new ApiError(409, [BOOK_CHANGED]);
		throw e;
	}
	account.book = { ...account.book, version: saved.version };
	invalidateViews();
	return saved;
}

/** `{settings, choices}` of the book: the saved document, or the default for the book. */
export const loadSettings = () => call('/api/me/settings');

/**
 * Validates and stores a settings document.
 * @returns {Promise<{settings: object, choices: object}>}
 */
export async function saveSettings(doc) {
	const saved = await call('/api/me/settings', { method: 'PUT', json: doc });
	invalidateViews();
	return saved;
}

/**
 * Changes preferences (any of `assistant_enabled`, `retention`, `consent_version`).
 * @param {object} changes
 */
export async function savePreferences(changes) {
	account.preferences = await call('/api/me/preferences', { method: 'PUT', json: changes });
	return account.preferences;
}

/**
 * One page of the activity record, newest first.
 * @param {number | null} [before] id of the oldest item already shown
 * @returns {Promise<{items: any[], next: number | null}>}
 */
export const activity = (before = null) => call(before == null ? '/api/me/activity' : `/api/me/activity?before=${before}`);

/** The account's export (journal, settings, preferences, conversations, activity) as the parsed document. */
export const exportAll = () => call('/api/me/export');

/**
 * Creates the account's book.
 * @param {'demo' | 'empty'} kind
 */
export async function createBook(kind) {
	await call('/api/me/book', { method: 'POST', json: { kind } });
	invalidateViews({ remount: true });
	return refresh();
}

/** Deletes the book with its settings, conversations and proposals. The account stays. */
export async function deleteBook() {
	await call('/api/me/book', { method: 'DELETE' });
	invalidateViews({ remount: true });
	return refresh();
}

/**
 * Deletes the account and everything stored for it, then ends the session here.
 * The server needs the word `DELETE` as confirmation.
 */
export async function deleteAccount() {
	try {
		await call('/api/me', { method: 'DELETE', json: { confirm: DELETE_CONFIRMATION } });
	} catch (e) {
		// A server without account deletion erased nothing, so its refusal is shown as it is.
		if (e instanceof ApiError && e.status === 503 && e.code !== DELETION_NOT_CONFIGURED_CODE) {
			throw new ApiError(503, [DELETION_INCOMPLETE]);
		}
		throw e;
	}
	// The account is gone, so the session is useless whether or not the sign-in service
	// confirms its end.
	await need()
		.signOut('local')
		.catch(() => {});
	clearAccount();
	invalidateViews({ remount: true });
}

/** Ends the session on every device, then forgets the account here. */
export async function signOutEverywhere() {
	await need().signOut('global');
	clearAccount();
	invalidateViews({ remount: true });
}

/**
 * Starts a sandbox: an anonymous session whose book the server seeds with the demo on the
 * first read (`ensureLoaded`, so the session change the sign-in causes does not read twice).
 * When the sandbox cannot be had, the session is ended again so the visitor is not left
 * signed in to an empty account.
 */
export async function startSandbox() {
	await need().signInAnonymously();
	try {
		await ensureLoaded();
	} catch (e) {
		await need()
			.signOut('local')
			.catch(() => {});
		clearAccount();
		if (e instanceof ApiError && e.status === 429) {
			throw new ApiError(429, ['Too many sandboxes were started from this network today. Try again tomorrow.']);
		}
		if (e instanceof ApiError && e.status === 503) {
			throw new ApiError(503, ['A sandbox cannot be started right now. Try again in a moment.']);
		}
		throw e;
	}
	invalidateViews({ remount: true });
}
