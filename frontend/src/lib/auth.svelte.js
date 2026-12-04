/**
 * Accounts. The sign-in service is optional: the app asks the API for its public settings
 * once (`GET /api/config`) and shows account features only when they say `auth: true`. The
 * Supabase client is created from those values at runtime, so one build serves every
 * environment, and it is loaded only when accounts exist.
 *
 * `auth` is the session state; `account` is what `GET /api/me` says about the signed-in
 * user (its email and the stored, still wrapped, vault key). Passwords never reach this
 * module: callers pass the auth secret derived in the browser (crypto.js), which is what the
 * sign-in service stores in place of a password. Every `/api/me/*` call goes through `authFetch` / `authJson`, which attach the access
 * token, refresh it once on a 401 and translate the failures the API documents (401, 422,
 * 429, 503) into messages.
 */

import { invalidateViews } from './revision.svelte.js';

export const auth = $state({
	ready: false,
	available: false,
	session: null,
	/** True once a request was refused and the token could not be refreshed. */
	expired: false,
	/** True while the session comes from a password-recovery link. */
	recovery: false
});

export const account = $state({
	loaded: false,
	user: null,
	/** `{kdf, wrapped_key, book_version, book_bytes}` or null when no vault exists yet. */
	vault: null,
	/** True once the API answered 503: signed-in routes are off and the app shows the demo. */
	unavailable: false
});

/** A failed API call; `messages` are shown to the person as they are. */
export class ApiError extends Error {
	/**
	 * @param {number} status
	 * @param {string[]} messages
	 */
	constructor(status, messages) {
		super(messages.join(' '));
		this.status = status;
		this.messages = messages;
	}
}

let client = null;
let initPromise = null;
let accountPromise = null;
/** @type {Set<(session: any) => void>} */
const sessionListeners = new Set();

/** Calls `fn(session)` whenever the session changes. Returns the unsubscribe function. */
export function onSession(fn) {
	sessionListeners.add(fn);
	return () => sessionListeners.delete(fn);
}

/** Whether views and settings come from the person's own book. */
export function isSignedIn() {
	return auth.available && !!auth.session && !account.unavailable;
}

/** Read the runtime configuration and restore a stored session. Safe to call repeatedly. */
export function initAuth() {
	initPromise ??= (async () => {
		try {
			const res = await fetch('/api/config');
			const type = res.headers.get('content-type') ?? '';
			if (!res.ok || !type.includes('json')) return;
			const config = await res.json();
			if (!config.auth || !config.supabase_url || !config.supabase_anon_key) return;
			const { createClient } = await import('@supabase/supabase-js');
			client = createClient(config.supabase_url, config.supabase_anon_key);
			const { data } = await client.auth.getSession();
			auth.session = data.session;
			auth.available = true;
			// The callback only records state; calling the client from inside it would deadlock.
			client.auth.onAuthStateChange((event, session) => {
				const before = auth.session?.user?.id;
				if (event === 'PASSWORD_RECOVERY') auth.recovery = true;
				if (!session) auth.recovery = false;
				// A session that replaces an expired one may belong to the same user, but what
				// was loaded while the token was refused is empty, so it is loaded again.
				const recovered = !!session && auth.expired;
				auth.session = session;
				if (session) auth.expired = false;
				if (recovered || before !== session?.user?.id) {
					resetAccount();
					invalidateViews({ remount: true });
				}
				for (const fn of sessionListeners) fn(session);
			});
		} catch {
			// No reachable configuration means no accounts.
			client = null;
			auth.available = false;
		} finally {
			auth.ready = true;
		}
	})();
	return initPromise;
}

function resetAccount() {
	accountPromise = null;
	account.loaded = false;
	account.user = null;
	account.vault = null;
	account.unavailable = false;
}

function fail(error) {
	if (!error) return;
	if (/fetch/i.test(error.name ?? '') || error.message === 'Failed to fetch') {
		throw new Error('The sign-in service is not reachable. Try again in a moment.');
	}
	throw new Error(error.message);
}

/**
 * Sign in with the auth secret. A refused sign-in is reported with one fixed message whether
 * the email or the secret is wrong, so the answer does not reveal which emails have accounts.
 * @param {string} email
 * @param {string} authSecret
 */
export async function signInWithSecret(email, authSecret) {
	await initAuth();
	const { error } = await client.auth.signInWithPassword({ email, password: authSecret });
	if (error?.code === 'invalid_credentials') throw new Error(WRONG_CREDENTIALS);
	fail(error);
}

export const WRONG_CREDENTIALS = 'Email or password is incorrect.';

/** @returns {Promise<{needsConfirmation: boolean}>} */
export async function signUpWithSecret(email, authSecret) {
	await initAuth();
	const { data, error } = await client.auth.signUp({ email, password: authSecret });
	fail(error);
	return { needsConfirmation: !data.session };
}

/** Sets the signed-in user's sign-in secret. */
export async function updateSecret(authSecret) {
	await initAuth();
	fail((await client.auth.updateUser({ password: authSecret })).error);
}

/** Emails a password-recovery link that opens `/login/reset`. */
export async function sendRecoveryEmail(email) {
	await initAuth();
	fail((await client.auth.resetPasswordForEmail(email, { redirectTo: `${location.origin}/login/reset` })).error);
}

export async function signOut() {
	await initAuth();
	if (client) fail((await client.auth.signOut()).error);
}

async function accessToken(refresh) {
	if (!client) return null;
	const { data } = refresh ? await client.auth.refreshSession() : await client.auth.getSession();
	return data.session?.access_token ?? null;
}

/**
 * fetch() for `/api/me/*`: adds the bearer token and, when the API answers 401, refreshes the
 * token and sends the request once more. A second 401 marks the session as expired.
 * @param {string} path
 * @param {RequestInit} [init]
 */
export async function authFetch(path, init = {}) {
	await initAuth();
	const send = (token) => {
		const headers = new Headers(init.headers);
		if (token) headers.set('Authorization', `Bearer ${token}`);
		return fetch(path, { ...init, headers });
	};
	let res = await send(await accessToken(false));
	if (res.status === 401) {
		res = await send(await accessToken(true));
		if (res.status === 401) auth.expired = true;
	}
	return res;
}

const messageOf = (m) => (typeof m === 'string' ? m : (m?.msg ?? 'The request was rejected.'));

/** Messages of a 422 body: `{detail: [...]}` or `{errors: [...]}`. */
export function rejectionMessages(body) {
	const list = body?.detail ?? body?.errors;
	if (Array.isArray(list) && list.length > 0) return list.map(messageOf);
	if (typeof list === 'string') return [list];
	return ['The request was rejected.'];
}

/**
 * authFetch with a JSON body and a parsed JSON answer.
 * @param {string} path
 * @param {{method?: string, json?: any}} [options]
 * @returns {Promise<any>} the body, or null for 204
 * @throws {ApiError} with messages for 401, 422, 429, 503 and any other non-2xx status
 */
export async function authJson(path, { method = 'GET', json } = {}) {
	const init = { method };
	if (json !== undefined) {
		init.body = JSON.stringify(json);
		init.headers = { 'Content-Type': 'application/json' };
	}
	let res;
	try {
		res = await authFetch(path, init);
	} catch {
		throw new ApiError(0, ['The server is not reachable. Check your connection and try again.']);
	}
	if (res.status === 204) return null;
	const body = await res.json().catch(() => null);
	if (res.ok) return body;
	if (res.status === 401) throw new ApiError(401, ['Your session expired. Sign in again.']);
	if (res.status === 429) throw new ApiError(429, ['Too many requests, try again in a minute.']);
	if (res.status === 503) {
		account.unavailable = true;
		invalidateViews({ remount: true });
		throw new ApiError(503, ['Accounts are unavailable right now. Showing the demo portfolio.']);
	}
	if (res.status === 413) throw new ApiError(413, ['That is larger than the server accepts.']);
	if (res.status === 422) throw new ApiError(422, rejectionMessages(body));
	throw new ApiError(res.status, [`The request failed (${res.status}).`]);
}

/**
 * Load `GET /api/me` once per session; `force` reads it again. Resolves with the account state.
 * @param {boolean} [force]
 */
export function loadAccount(force = false) {
	if (force) accountPromise = null;
	accountPromise ??= (async () => {
		try {
			const me = await authJson('/api/me');
			account.user = me.user;
			account.vault = me.vault;
		} catch (e) {
			if (!(e instanceof ApiError)) throw e;
			// 401 leaves `auth.expired` set and 503 leaves `account.unavailable` set; the
			// app falls back to the demo either way.
			account.vault = null;
		} finally {
			account.loaded = true;
		}
		return account;
	})();
	return accountPromise;
}
