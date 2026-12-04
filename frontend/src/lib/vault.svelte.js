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
 *
 * Every wipe starts a new generation. An asynchronous step that began in an earlier generation
 * (a save, a load, a sign-in) throws `SessionChanged` instead of storing its result, so a
 * response that arrives after a lock, sign-out or change of user never repopulates the key or
 * the plaintext.
 */

import {
	KDF,
	DecryptError,
	deriveKeys,
	keyAad,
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
	SERVER_UNREACHABLE,
	authJson,
	initAuth,
	loadAccount,
	onSession,
	sessionUserId,
	signInWithSecret,
	signUpWithSecret,
	updateSecret,
	signOut
} from './auth.svelte.js';
import { guestGet, guestSet, guestClear } from './guest.js';
import { makeBackup, openBackup } from './backup.js';
import { invalidateViews } from './revision.svelte.js';
import { planUnlock } from './unlock.js';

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

/** Raised when the session was locked, signed out or replaced while a step was running. */
export class SessionChanged extends Error {
	constructor() {
		super('Your session changed while this was in progress. Unlock your portfolio and try again.');
		this.name = 'SessionChanged';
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
/** Counts wipes; see `SessionChanged`. */
let generation = 0;

const aad = (purpose) => `${userId}:${purpose}`;

/** @param {number} gen a generation read before an asynchronous step began */
function assertCurrent(gen) {
	if (gen !== generation) throw new SessionChanged();
}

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

/**
 * Runs an engine function by name. The engine holds no book of its own: every call carries the
 * text it works on, so a caller that keeps its own copy of a book (the assistant's demo
 * conversation) uses it directly.
 */
export const vaultCall = call;

/** @type {Set<() => void>} */
const wipeListeners = new Set();

/**
 * Calls `fn` whenever the key and the plaintext are dropped (lock, sign-out, a change of
 * user, deletion). Whatever a subscriber derived from the book must go with it. Returns the
 * unsubscribe function.
 */
export function onWipe(fn) {
	wipeListeners.add(fn);
	return () => wipeListeners.delete(fn);
}

/** Drops the key and every plaintext, and stops the engine worker that holds the book. */
function wipe() {
	generation += 1;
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
	for (const fn of wipeListeners) {
		try {
			fn();
		} catch {
			// A failing subscriber must not keep the rest of the wipe from running.
		}
	}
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
			if (auth.session) {
				// A failed read leaves the account unloaded; the Unlock card reads it again with
				// the password and reports the failure there.
				await loadAccount().catch(() => {});
			} else {
				await resumeGuest();
			}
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
 * current: its `book_bytes` says whether a book exists to be read. A settings blob that cannot
 * be opened counts as absent (the book's defaults apply) and the next settings save replaces it;
 * the book is the portfolio, so one that cannot be opened is an error.
 * @param {number} gen
 */
async function loadBook(gen) {
	const key = userKey;
	const hasBook = (account.vault?.book_bytes ?? 0) > 0;
	const [book, settings] = await Promise.all([
		hasBook ? readBook() : null,
		hasBook ? authJson('/api/me/settings') : { ciphertext: null }
	]);
	assertCurrent(gen);
	let text = null;
	let doc = null;
	if (book) {
		try {
			text = await decryptText(book.ciphertext, key, aad('book'));
		} catch (e) {
			if (e instanceof DecryptError) {
				throw new Error('Your portfolio could not be opened: its data is damaged or was made with a different key.');
			}
			throw e;
		}
		if (settings?.ciphertext) {
			try {
				doc = await decryptJson(settings.ciphertext, key, aad('settings'));
			} catch (e) {
				if (!(e instanceof DecryptError)) throw e;
			}
		}
		assertCurrent(gen);
		version = book.version;
	} else {
		version = account.vault?.book_version ?? 0;
	}
	journal = text;
	settingsDoc = doc;
	vault.hasBook = journal !== null;
	changed();
}

/**
 * Makes the vault of a new account. Resolves with the user key, or with null when the server
 * answers 409 because a vault already exists (the account is then read again).
 */
async function createVault(wrapKey, id) {
	const key = await newUserKey();
	try {
		await authJson('/api/me/vault', {
			method: 'POST',
			json: { kdf: KDF, wrapped_key: await wrapUserKey(key, wrapKey, keyAad(id)) }
		});
	} catch (e) {
		if (e instanceof ApiError && e.status === 409) {
			await loadAccount(true);
			return null;
		}
		throw e;
	}
	await loadAccount(true);
	return key;
}

/** Best-effort write of the stored wrapped keys; `expected` is the value the server must still hold. */
async function putVault({ wrapped, expected, previous }) {
	return authJson('/api/me/vault', {
		method: 'PUT',
		json: { kdf: KDF, wrapped_key: wrapped, expected_wrapped_key: expected, previous_wrapped_key: previous }
	});
}

/**
 * Opens the vault that `account.vault` describes with the wrapping key, repairing an unfinished
 * password change on the way (see unlock.js).
 * @param {{wrongPassword: string, proveSecret?: () => Promise<void>}} options `proveSecret` must
 *   succeed before an old wrapped key is restored: it shows that the sign-in secret still is the
 *   one of this password.
 */
async function openStoredVault(wrapKey, id, { wrongPassword, proveSecret }) {
	const stored = account.vault;
	const { action, key } = await planUnlock(stored, wrapKey, keyAad(id));
	if (action === 'wrong-password') throw new Error(wrongPassword);
	if (action === 'open-and-clear') {
		await putVault({ wrapped: stored.wrapped_key, expected: stored.wrapped_key, previous: null }).catch(() => {});
	} else if (action === 'restore-previous') {
		if (proveSecret) {
			try {
				await proveSecret();
			} catch {
				throw new Error(wrongPassword);
			}
		}
		await putVault({ wrapped: stored.previous_wrapped_key, expected: stored.wrapped_key, previous: null }).catch(() => {});
	}
	return key;
}

/**
 * The user key of an account: opens its vault, or creates the vault when the server said there
 * is none. A concurrent creation (409) continues as an unlock of the vault that won.
 */
async function obtainKey(wrapKey, id, options) {
	if (!account.vault) {
		const created = await createVault(wrapKey, id);
		if (created) return created;
		if (!account.vault) throw new Error(SERVER_UNREACHABLE);
	}
	return openStoredVault(wrapKey, id, options);
}

/** Reads the account and checks it belongs to the signed-in session. @returns {Promise<string>} the user id */
async function loadAccountOfSession() {
	const id = await sessionUserId();
	if (!id) throw new Error('Your session expired. Sign in again.');
	await loadAccount(true);
	if (account.user?.id !== id) throw new Error('The account does not match the signed-in session. Sign in again.');
	return id;
}

async function openAccount(key, email, id, gen) {
	assertCurrent(gen);
	userKey = key;
	userId = id;
	vault.mode = 'account';
	vault.email = email;
	vault.open = true;
	try {
		await loadBook(gen);
	} catch (e) {
		if (gen === generation) wipe();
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
	const gen = generation;
	warmEngine();
	const { authSecret, wrapKey } = await deriveKeys(email, password);
	const { needsConfirmation } = await signUpWithSecret(email, authSecret);
	if (needsConfirmation) return { needsConfirmation };
	const id = await loadAccountOfSession();
	const key = await obtainKey(wrapKey, id, { wrongPassword: 'Your vault could not be opened with this password.' });
	await openAccount(key, email, id, gen);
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
	const gen = generation;
	warmEngine();
	const { authSecret, wrapKey } = await deriveKeys(email, password);
	await signInWithSecret(email, authSecret);
	const id = await loadAccountOfSession();
	const key = await obtainKey(wrapKey, id, { wrongPassword: 'Your vault could not be opened with this password.' });
	await openAccount(key, email, id, gen);
}

/** Opens the vault of the signed-in session with the password. @throws {Error} 'Incorrect password.' */
export async function unlock(password) {
	const gen = generation;
	warmEngine();
	const email = auth.session?.user?.email;
	if (!email) throw new Error('Your session expired. Sign in again.');
	const { authSecret, wrapKey } = await deriveKeys(email, password);
	const id = await loadAccountOfSession();
	const proveSecret = () => signInWithSecret(email, authSecret);
	if (!account.vault) {
		// A session without a vault is an unfinished sign-up: the password is proved against the
		// account before a vault is made with it.
		try {
			await proveSecret();
		} catch {
			throw new Error('Incorrect password.');
		}
	}
	const key = await obtainKey(wrapKey, id, { wrongPassword: 'Incorrect password.', proveSecret });
	await openAccount(key, email, id, gen);
}

/** Signs out and drops everything in memory, even when the sign-in service cannot be reached; then returns to the guest portfolio of this browser, if any. */
export async function signOutAll() {
	try {
		await signOut();
	} finally {
		wipe();
	}
	await resumeGuest();
}

// ─── Writing ──────────────────────────────────────────────────────────────────────────────

async function putBook(text, gen) {
	const ciphertext = await encryptText(text, userKey, aad('book'));
	assertCurrent(gen);
	try {
		const stored = await authJson('/api/me/book', { method: 'PUT', json: { ciphertext, base_version: version } });
		assertCurrent(gen);
		version = stored.version;
	} catch (e) {
		if (e instanceof ApiError && e.status === 409) {
			assertCurrent(gen);
			await loadAccount(true);
			await loadBook(gen);
			throw new BookConflict();
		}
		throw e;
	}
}

async function persistBook(text) {
	const gen = generation;
	if (vault.mode === 'guest') await guestSet('book', text);
	else await putBook(text, gen);
	assertCurrent(gen);
	journal = text;
	vault.hasBook = true;
	changed();
}

async function persistSettings(document) {
	const gen = generation;
	if (vault.mode === 'guest') {
		await guestSet('settings', document);
	} else {
		const ciphertext = await encryptJson(document, userKey, aad('settings'));
		assertCurrent(gen);
		await authJson('/api/me/settings', { method: 'PUT', json: { ciphertext } });
	}
	assertCurrent(gen);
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
 * `{errors, entry}` of `draft` against the open book: its errors, and the booked text that
 * `recordDraft` would append when there are none. Nothing is written.
 * @returns {Promise<{errors: string[], entry: string}>}
 */
export function previewDraft(draft) {
	return call('preview', { journal, draft });
}

/** `{columns, rows, truncated}` of one read-only BQL SELECT over the open book. */
export function queryBook(bql) {
	return call('query', { journal, bql });
}

/** The facts needed to write entries and queries against the open book. */
export function bookContext() {
	return call('context', { journal });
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

/**
 * Re-wraps the user key under a new password. The stored data is not re-encrypted.
 *
 * Three steps, each safe to interrupt (unlock.js repairs the state left by a crash between
 * them):
 *  1. store the new wrapped key and keep the old one as `previous_wrapped_key`;
 *  2. set the new sign-in secret;
 *  3. drop the previous key. If step 2 fails, the old wrapped key is put back instead.
 * Steps 1 and 3 are guarded by the wrapped key the server must still hold.
 */
export async function changePassword(current, next) {
	if (vault.mode !== 'account') throw new Error('Sign in to change your password.');
	const gen = generation;
	const key = userKey;
	const id = userId;
	const email = vault.email;
	const old = await deriveKeys(email, current);
	await loadAccount(true);
	assertCurrent(gen);
	const oldWrapped = account.vault.wrapped_key;
	try {
		await unwrapUserKey(oldWrapped, old.wrapKey, keyAad(id));
	} catch (e) {
		if (e instanceof DecryptError) throw new Error('Current password is incorrect.');
		throw e;
	}
	const fresh = await deriveKeys(email, next);
	const newWrapped = await wrapUserKey(key, fresh.wrapKey, keyAad(id));
	assertCurrent(gen);
	try {
		await putVault({ wrapped: newWrapped, expected: oldWrapped, previous: oldWrapped });
	} catch (e) {
		if (e instanceof ApiError && e.status === 409) {
			throw new Error('Your account was changed in another session. Reload the page and try again.');
		}
		throw e;
	}
	try {
		await updateSecret(fresh.authSecret);
	} catch (e) {
		await putVault({ wrapped: oldWrapped, expected: newWrapped, previous: null }).catch(() => {});
		throw new Error(`The password was not changed (${e.message}). Your current password still works.`);
	}
	await putVault({ wrapped: newWrapped, expected: newWrapped, previous: null }).catch(() => {});
	if (gen === generation) await loadAccount(true).catch(() => {});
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
	const gen = generation;
	await authJson('/api/me/book', { method: 'DELETE' });
	await loadAccount(true);
	assertCurrent(gen);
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
 * Finishes a password recovery. Only a recovery session (the one a reset email's link opens)
 * may do it: it proves control of the email. The old vault is deleted first (its contents cannot
 * be opened without the lost password), then the new sign-in secret is set, then the new, empty
 * vault is made and opened. Each step may be repeated after a failure: deleting a missing vault
 * is accepted, and so is setting the sign-in secret to the value it already has.
 */
export async function restartVault(newPassword) {
	if (!auth.recovery) throw new Error('Open the link from the reset email to set a new password.');
	const gen = generation;
	const email = auth.session?.user?.email;
	if (!email) throw new Error('This recovery link has expired. Request a new one.');
	warmEngine();
	const { authSecret, wrapKey } = await deriveKeys(email, newPassword);
	try {
		await authJson('/api/me/vault', { method: 'DELETE' });
	} catch (e) {
		if (!(e instanceof ApiError && e.status === 404)) throw e;
	}
	await updateSecret(authSecret, { tolerateSame: true });
	const id = await loadAccountOfSession();
	const key = await obtainKey(wrapKey, id, { wrongPassword: 'Your vault could not be opened with this password.' });
	await openAccount(key, email, id, gen);
	auth.recovery = false;
}
