/**
 * The open portfolio, in memory.
 *
 * A portfolio is one beancount text (`journal`) and an optional settings document. Two kinds
 * exist:
 *
 * - `account`: the text and the document are stored encrypted on the server. They are opened
 *   with the user key, which is unwrapped from the password at sign-in or unlock and lives
 *   only in this module's memory: no storage API ever holds the key or any plaintext of an
 *   account. Locking, signing out or a change of user drops all of it and stops the engine
 *   worker, which holds the plain book while it computes.
 * - `guest`: no account and no key. The text and document are kept as they are in this
 *   browser's IndexedDB (guest.js) and are never sent anywhere.
 *
 * Every number the pages show is computed here, in the browser, by the engine (engine.js).
 * `recompute()` returns the views of the open portfolio and keeps the last result, so pages
 * share one computation until the text or the settings change.
 *
 * Writes use the book's version: the server refuses a write whose `base_version` is not the
 * stored one, which means another session saved in between. The book is then read again and
 * the caller gets a `BookConflict`.
 */

import {
	KDF,
	DecryptError,
	deriveKeys,
	newUserKey,
	wrapUserKey,
	unwrapUserKey,
	encryptText,
	encryptJson,
	decryptText,
	decryptJson
} from './crypto.js';
import { engine } from './engine.js';
import {
	auth,
	account,
	ApiError,
	authJson,
	initAuth,
	loadAccount,
	onSession,
	signInWithSecret,
	signUpWithSecret,
	updateSecret,
	signOut
} from './auth.svelte.js';
import { guestGet, guestSet, guestClear } from './guest.js';
import { makeBackup, openBackup } from './backup.js';
import { invalidateViews } from './revision.svelte.js';

export const vault = $state({
	/** 'account' | 'guest' | null (nothing open) */
	mode: /** @type {'account' | 'guest' | null} */ (null),
	/** A portfolio session is open: the key is in memory (account) or the guest store is read. */
	open: false,
	/** The open portfolio has a book; false while the person is still choosing how to start. */
	hasBook: false,
	email: /** @type {string | null} */ (null),
	/** True once `initVault()` has looked at the session and the guest store. */
	ready: false,
	/** The engine is computing views. */
	computing: false,
	/** The engine's current boot stage, while it boots. */
	stage: ''
});

/** Raised when another session saved the book first; the book has been read again. */
export class BookConflict extends Error {
	constructor() {
		super('Another session changed your portfolio. It was reloaded with the latest version: review it and try again.');
		this.name = 'BookConflict';
	}
}

/** The messages to show for any error this module or the engine raises. @returns {string[]} */
export function messagesOf(e) {
	if (Array.isArray(e?.messages) && e.messages.length > 0) return e.messages;
	if (Array.isArray(e?.errors) && e.errors.length > 0) return e.errors;
	return [e?.message || 'Something went wrong.'];
}

// Secrets and plaintext. Deliberately plain variables: nothing here is reactive, serialised or
// reachable from a storage API.
/** @type {CryptoKey | null} */
let userKey = null;
let userId = null;
/** @type {string | null} */
let journal = null;
let version = 0;
/** @type {object | null} */
let settingsDoc = null;
/** @type {Record<string, any> | null} */
let views = null;
/** @type {{journal: string, doc: string} | null} */
let viewsFor = null;
/** @type {{journal: string, doc: string, promise: Promise<any>} | null} */
let inflight = null;

const aad = (purpose) => `${userId}:${purpose}`;

/** The open portfolio's beancount text, or null. */
export const vaultJournal = () => journal;
/** The open portfolio's settings document, or null for the book's default. */
export const vaultSettingsDoc = () => settingsDoc;

// ─── The engine ───────────────────────────────────────────────────────────────────────────

const onStage = (stage) => {
	vault.stage = stage;
};

/** Starts booting the engine in the background so the boot overlaps whatever the person is doing. */
export function warmEngine() {
	engine.ready(onStage).then(
		() => {
			vault.stage = '';
		},
		() => {
			vault.stage = '';
		}
	);
}

async function call(name, args) {
	try {
		await engine.ready(onStage);
	} finally {
		vault.stage = '';
	}
	return engine.call(name, args);
}

// ─── State ────────────────────────────────────────────────────────────────────────────────

/** Drops the key and every plaintext, and stops the engine worker that holds the book. */
function wipe() {
	userKey = null;
	userId = null;
	journal = null;
	version = 0;
	settingsDoc = null;
	views = null;
	viewsFor = null;
	inflight = null;
	vault.mode = null;
	vault.open = false;
	vault.hasBook = false;
	vault.email = null;
	vault.computing = false;
	engine.terminate();
	invalidateViews({ remount: true });
}

/** The text or the settings changed: the cached views no longer describe the portfolio. */
function changed() {
	views = null;
	viewsFor = null;
	invalidateViews();
}

/** Forgets the key and the plaintext. The session stays; the Unlock card asks for the password. */
export function lock() {
	wipe();
}

onSession((session) => {
	if (vault.mode !== 'account') return;
	if (!session || (userId && session.user.id !== userId)) wipe();
});

let initPromise = null;

/** Looks at the session and the guest store once. Safe to call repeatedly. */
export function initVault() {
	initPromise ??= (async () => {
		try {
			await initAuth();
			if (auth.session) await loadAccount();
			else await resumeGuest();
		} finally {
			vault.ready = true;
		}
	})();
	return initPromise;
}

// ─── Guest ────────────────────────────────────────────────────────────────────────────────

async function resumeGuest() {
	try {
		const book = await guestGet('book');
		if (typeof book !== 'string') return;
		journal = book;
		settingsDoc = (await guestGet('settings')) ?? null;
		vault.mode = 'guest';
		vault.open = true;
		vault.hasBook = true;
		invalidateViews({ remount: true });
	} catch {
		// Without IndexedDB there is no guest portfolio to resume.
	}
}

/** Opens a guest session with no book yet; `createBook` makes one. */
export function startGuest() {
	journal = null;
	settingsDoc = null;
	vault.mode = 'guest';
	vault.open = true;
	vault.hasBook = false;
	changed();
	invalidateViews({ remount: true });
}

/** Deletes the guest portfolio from this browser. */
export async function deleteGuest() {
	await guestClear();
	wipe();
}

// ─── Account: reading ─────────────────────────────────────────────────────────────────────

async function readBook() {
	try {
		return await authJson('/api/me/book');
	} catch (e) {
		if (e instanceof ApiError && e.status === 404) return null;
		throw e;
	}
}

/**
 * Reads and decrypts the book and the settings from the server. `account.vault` must be
 * current: its `book_bytes` says whether a book exists to be read.
 */
async function loadBook() {
	try {
		const hasBook = (account.vault?.book_bytes ?? 0) > 0;
		const [book, settings] = await Promise.all([
			hasBook ? readBook() : null,
			hasBook ? authJson('/api/me/settings') : { ciphertext: null }
		]);
		if (book) {
			journal = await decryptText(book.ciphertext, userKey, aad('book'));
			version = book.version;
			settingsDoc = settings.ciphertext ? await decryptJson(settings.ciphertext, userKey, aad('settings')) : null;
		} else {
			journal = null;
			version = account.vault?.book_version ?? 0;
			settingsDoc = null;
		}
	} catch (e) {
		if (e instanceof DecryptError) {
			throw new Error('Your portfolio could not be opened: its data is damaged or was made with a different key.');
		}
		throw e;
	}
	vault.hasBook = journal !== null;
	changed();
}

async function createVault(wrapKey) {
	const key = await newUserKey();
	const stored = await authJson('/api/me/vault', {
		method: 'PUT',
		json: { kdf: KDF, wrapped_key: await wrapUserKey(key, wrapKey) }
	});
	account.vault = stored;
	return key;
}

async function openAccount(key, email) {
	userKey = key;
	userId = account.user?.id ?? auth.session?.user?.id ?? null;
	vault.mode = 'account';
	vault.email = email;
	vault.open = true;
	try {
		await loadBook();
	} catch (e) {
		wipe();
		throw e;
	}
	invalidateViews({ remount: true });
}

// ─── Account: sign-up, sign-in, unlock ────────────────────────────────────────────────────

/**
 * Creates an account and its vault. A guest portfolio kept in this browser moves into the new
 * account, encrypted, and is removed from the browser.
 * @returns {Promise<{needsConfirmation: boolean}>}
 */
export async function signUp(email, password) {
	warmEngine();
	const { authSecret, wrapKey } = await deriveKeys(email, password);
	const { needsConfirmation } = await signUpWithSecret(email, authSecret);
	if (needsConfirmation) return { needsConfirmation };
	await loadAccount(true);
	await openAccount(await createVault(wrapKey), email);
	let guestBook;
	try {
		guestBook = await guestGet('book');
	} catch {
		guestBook = undefined;
	}
	if (typeof guestBook === 'string') {
		const guestSettings = (await guestGet('settings')) ?? null;
		await persistBook(guestBook);
		if (guestSettings) await persistSettings(guestSettings);
		await guestClear();
		invalidateViews({ remount: true });
	}
	return { needsConfirmation: false };
}

/** Signs in and opens the vault. A wrong email or password gives one fixed message. */
export async function signIn(email, password) {
	warmEngine();
	const { authSecret, wrapKey } = await deriveKeys(email, password);
	await signInWithSecret(email, authSecret);
	await loadAccount(true);
	let key;
	if (!account.vault) {
		key = await createVault(wrapKey);
	} else {
		try {
			key = await unwrapUserKey(account.vault.wrapped_key, wrapKey);
		} catch (e) {
			if (!(e instanceof DecryptError)) throw e;
			throw new Error('Your vault could not be opened with this password.');
		}
	}
	await openAccount(key, email);
}

/** Opens the vault of the signed-in session with the password. @throws {Error} 'Incorrect password.' */
export async function unlock(password) {
	warmEngine();
	const email = auth.session?.user?.email;
	if (!email) throw new Error('Your session expired. Sign in again.');
	const { authSecret, wrapKey } = await deriveKeys(email, password);
	await loadAccount(true);
	let key;
	if (!account.vault) {
		// A session without a vault is an unfinished sign-up: the password is proved against the
		// account before a vault is made with it.
		try {
			await signInWithSecret(email, authSecret);
		} catch {
			throw new Error('Incorrect password.');
		}
		key = await createVault(wrapKey);
	} else {
		try {
			key = await unwrapUserKey(account.vault.wrapped_key, wrapKey);
		} catch (e) {
			if (e instanceof DecryptError) throw new Error('Incorrect password.');
			throw e;
		}
	}
	await openAccount(key, email);
}

/** Signs out, drops everything in memory and returns to the guest portfolio of this browser, if any. */
export async function signOutAll() {
	await signOut();
	wipe();
	await resumeGuest();
}

// ─── Writing ──────────────────────────────────────────────────────────────────────────────

async function putBook(text) {
	const ciphertext = await encryptText(text, userKey, aad('book'));
	try {
		const stored = await authJson('/api/me/book', { method: 'PUT', json: { ciphertext, base_version: version } });
		version = stored.version;
	} catch (e) {
		if (e instanceof ApiError && e.status === 409) {
			await loadAccount(true);
			await loadBook();
			throw new BookConflict();
		}
		throw e;
	}
}

async function persistBook(text) {
	if (vault.mode === 'guest') await guestSet('book', text);
	else await putBook(text);
	journal = text;
	vault.hasBook = true;
	changed();
}

async function persistSettings(document) {
	if (vault.mode === 'guest') {
		await guestSet('settings', document);
	} else {
		const ciphertext = await encryptJson(document, userKey, aad('settings'));
		await authJson('/api/me/settings', { method: 'PUT', json: { ciphertext } });
	}
	settingsDoc = document;
	changed();
}

/** Makes the portfolio's book from a seed (`demo` or `empty`). @param {'demo' | 'empty'} kind */
export async function createBook(kind) {
	await persistBook(await call('seed', { kind }));
	invalidateViews({ remount: true });
}

/**
 * Stores `text` as the book and makes it the open one. For an account it is encrypted and sent
 * with the version it was read at.
 * @throws {BookConflict} when another session saved first
 */
export function save(text) {
	return persistBook(text);
}

/**
 * Validates a settings document against the book, stores it and returns the settings the
 * pages should edit next.
 * @throws {import('./engine.js').EngineError} with one message per problem when it is invalid
 */
export async function saveSettings(document) {
	const normalised = await call('validate_settings', { journal, document });
	await persistSettings(normalised);
	return call('settings', { journal, document: normalised });
}

/** `{settings, choices}` of the open book: its stored document, or `document` when given (null for the default). */
export function loadSettings(document = settingsDoc) {
	return call('settings', { journal, document });
}

// ─── Reading ──────────────────────────────────────────────────────────────────────────────

/**
 * The views of the open portfolio. The last result is kept while the text and the settings
 * stay the same; concurrent callers share one computation.
 */
export function recompute() {
	if (!vault.open || journal === null) return Promise.reject(new Error('No portfolio is open.'));
	const key = { journal, doc: JSON.stringify(settingsDoc) };
	if (views && viewsFor?.journal === key.journal && viewsFor.doc === key.doc) return Promise.resolve(views);
	if (inflight?.journal === key.journal && inflight.doc === key.doc) return inflight.promise;
	const mine = { ...key, promise: null };
	vault.computing = true;
	mine.promise = (async () => {
		try {
			const result = await call('views', { journal: key.journal, document: settingsDoc });
			if (inflight === mine) {
				views = result;
				viewsFor = key;
			}
			return result;
		} finally {
			if (inflight === mine) {
				inflight = null;
				vault.computing = false;
			}
		}
	})();
	inflight = mine;
	return mine.promise;
}

/** One page of transactions, newest first: `{items, next}`. */
export function listTransactions({ limit = 50, before = null, account: prefix = null } = {}) {
	return call('transactions', { journal, limit, before, account: prefix });
}

/** Errors of loading the book plus `draft`; empty when it may be recorded. @returns {Promise<string[]>} */
export function checkDraft(draft) {
	return call('check_draft', { journal, draft });
}

/**
 * Appends `draft` to the book and stores the result.
 * @throws {import('./engine.js').EngineError} with the gate's errors when the draft is rejected
 * @throws {BookConflict}
 */
export async function recordDraft(draft) {
	const next = await call('append', { journal, draft });
	await save(next);
}

// ─── Account management ───────────────────────────────────────────────────────────────────

async function putWrapped(wrapped) {
	const stored = await authJson('/api/me/vault', { method: 'PUT', json: { kdf: KDF, wrapped_key: wrapped } });
	account.vault = stored;
}

/**
 * Re-wraps the user key under a new password. The stored data is not re-encrypted. When the
 * sign-in secret cannot be updated afterwards, the previous wrapped key is put back.
 */
export async function changePassword(current, next) {
	if (vault.mode !== 'account') throw new Error('Sign in to change your password.');
	const email = vault.email;
	const old = await deriveKeys(email, current);
	await loadAccount(true);
	const oldWrapped = account.vault.wrapped_key;
	try {
		await unwrapUserKey(oldWrapped, old.wrapKey);
	} catch (e) {
		if (e instanceof DecryptError) throw new Error('Current password is incorrect.');
		throw e;
	}
	const fresh = await deriveKeys(email, next);
	await putWrapped(await wrapUserKey(userKey, fresh.wrapKey));
	try {
		await updateSecret(fresh.authSecret);
	} catch (e) {
		await putWrapped(oldWrapped).catch(() => {});
		throw new Error(`The password was not changed (${e.message}). Your current password still works.`);
	}
}

/** The encrypted backup file's text, made from what the server stores right now. */
export async function exportBackup() {
	const me = await loadAccount(true);
	const book = await readBook();
	if (!book) throw new Error('There is no portfolio to export.');
	const settings = await authJson('/api/me/settings');
	return makeBackup({
		email: vault.email,
		userId,
		kdf: me.vault.kdf,
		wrappedKey: me.vault.wrapped_key,
		book: book.ciphertext,
		settings: settings.ciphertext
	});
}

/** The portfolio's beancount text, unencrypted. */
export function exportJournal() {
	if (journal === null) throw new Error('There is no portfolio to export.');
	return journal;
}

/**
 * Replaces the portfolio with the contents of an encrypted backup, opened with the password it
 * was made with and stored again under the current user key.
 * @throws {import('./backup.js').BackupError}
 */
export async function importBackup(text, password) {
	if (vault.mode !== 'account') throw new Error('Sign in to import a backup.');
	const opened = await openBackup(text, password);
	// The imported book is loaded by the engine before anything is stored, so an unusable
	// file leaves the current portfolio untouched.
	await call('views', { journal: opened.journal, document: opened.settingsDoc });
	const document = opened.settingsDoc ?? (await call('settings', { journal: opened.journal, document: null })).settings;
	await persistBook(opened.journal);
	await persistSettings(document);
	invalidateViews({ remount: true });
}

/** Deletes the book and its settings, keeping the account and its vault. */
export async function deleteBook() {
	await authJson('/api/me/book', { method: 'DELETE' });
	await loadAccount(true);
	journal = null;
	settingsDoc = null;
	version = account.vault?.book_version ?? 0;
	vault.hasBook = false;
	changed();
	invalidateViews({ remount: true });
}

/** Deletes the vault (and with it the book and the settings) and signs out. */
export async function deleteAccountData() {
	await authJson('/api/me/vault', { method: 'DELETE' });
	await signOutAll();
}

/**
 * Finishes a password recovery: sets the new sign-in secret, replaces the vault (its old
 * contents cannot be opened without the lost password) and opens the new, empty one.
 */
export async function restartVault(newPassword) {
	const email = auth.session?.user?.email;
	if (!email) throw new Error('This recovery link has expired. Request a new one.');
	warmEngine();
	const { authSecret, wrapKey } = await deriveKeys(email, newPassword);
	await updateSecret(authSecret);
	try {
		await authJson('/api/me/vault', { method: 'DELETE' });
	} catch (e) {
		if (!(e instanceof ApiError && e.status === 404)) throw e;
	}
	await loadAccount(true);
	await openAccount(await createVault(wrapKey), email);
	auth.recovery = false;
}
