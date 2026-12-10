/**
 * Sessions. The sign-in service is optional: the app asks the API for its public settings
 * once (`GET /api/config`) and shows account features only when they say `auth: true`. The
 * Supabase client is created from those values at runtime, so one build serves every
 * environment, and it is loaded only when accounts exist.
 *
 * `auth` is the session state. What the signed-in user owns (the book, the preferences) is read
 * through `/api/me` into `account` (account.svelte.js); this module wires that module to the
 * session: it attaches the access token to every request, loads the account once the session is
 * known, and forgets it when the user changes.
 *
 * A user who enrolled an authenticator app holds a password-only session at first. The API
 * refuses such a token, so the account is loaded only after the code was entered
 * (`verifyCode`); until then `auth.needsCode` is true.
 */

import { account, clearAccount, configureAccount, ensureLoaded } from './account.svelte.js';
import { invalidateViews } from './revision.svelte.js';
import { ApiError, SERVER_UNREACHABLE, createTransport, messagesOf, rejectionMessages } from './transport.js';

export { ApiError, SERVER_UNREACHABLE, messagesOf, rejectionMessages };

export const auth = $state({
	ready: false,
	available: false,
	session: null,
	/** True once a request was refused and the token could not be refreshed. */
	expired: false,
	/** True while the session comes from a password-recovery link. */
	recovery: false,
	/** The server offers the assistant (`assistant` of the public configuration). */
	assistant: false,
	/** The labels of the data the assistant sends to the model, as the consent screen lists them. */
	assistantCategories: /** @type {string[]} */ ([]),
	/** The version of the consent text the assistant can be turned on with. */
	consentVersion: /** @type {number | null} */ (null),
	/** The session has not yet entered the code of the user's authenticator app. */
	needsCode: false,
	/** Why the account could not be read after the session was known, or null. */
	loadError: /** @type {string | null} */ (null)
});

export const WRONG_CREDENTIALS = 'errors.wrongCredentials';
export const WRONG_CODE = 'errors.wrongCode';
export const MIN_PASSWORD_LENGTH = 12;

/** The name an authenticator app is enrolled under; the sign-in service stores it, so it is not translated. */
const FACTOR_NAME = 'Authenticator app';
/** The catalog texts of `errors.passwordHint` and `errors.passwordTooShort` state this length. */
export const PASSWORD_HINT = 'errors.passwordHint';

let client = null;
let initPromise = null;
let settling = null;
/** Counts sign-ins in progress: each loads the account itself once it completes. */
let signingIn = 0;
/** @type {Set<(session: any) => void>} */
const sessionListeners = new Set();

/** Calls `fn(session)` whenever the session changes. Returns the unsubscribe function. */
export function onSession(fn) {
	sessionListeners.add(fn);
	return () => sessionListeners.delete(fn);
}

/** Whether views and settings come from a server-side book: a signed-in session or a sandbox. */
export function isSignedIn() {
	return auth.available && !!auth.session && !account.unavailable;
}

/** Whether the session is a sandbox, the throwaway account of a visitor. */
export function isSandbox() {
	return !!auth.session?.user?.is_anonymous;
}

async function accessToken(refreshed) {
	if (!client) return null;
	const { data } = refreshed ? await client.auth.refreshSession() : await client.auth.getSession();
	return data.session?.access_token ?? null;
}

/**
 * Brings `account` up to date with the session: asks for the authenticator code when the
 * session lacks it, otherwise reads the account. Runs once at a time.
 */
function settle() {
	if (settling) return settling;
	if (account.ready && !auth.needsCode) return Promise.resolve();
	settling = (async () => {
		auth.loadError = null;
		if (!client || !auth.session) {
			auth.needsCode = false;
			clearAccount();
			return;
		}
		if (!isSandbox()) {
			const { data } = await client.auth.mfa.getAuthenticatorAssuranceLevel();
			auth.needsCode = data?.nextLevel === 'aal2' && data.currentLevel !== 'aal2';
			if (auth.needsCode) {
				clearAccount();
				return;
			}
		}
		try {
			await ensureLoaded();
		} catch (e) {
			if (e?.code !== 'second-factor' && !account.unavailable) auth.loadError = messagesOf(e).join(' ');
		}
	})().finally(() => {
		settling = null;
	});
	return settling;
}

/** Read the runtime configuration, restore a stored session and load its account. Safe to call repeatedly. */
export function initAuth() {
	initPromise ??= (async () => {
		try {
			const res = await fetch('/api/config');
			const type = res.headers.get('content-type') ?? '';
			if (!res.ok || !type.includes('json')) return;
			const config = await res.json();
			auth.assistant = config.assistant === true;
			auth.assistantCategories = Array.isArray(config.assistant_categories) ? config.assistant_categories.map(String) : [];
			auth.consentVersion = Number.isInteger(config.consent_version) ? config.consent_version : null;
			if (!config.auth || !config.supabase_url || !config.supabase_anon_key) return;
			const { createClient } = await import('@supabase/supabase-js');
			client = createClient(config.supabase_url, config.supabase_anon_key);
			const transport = createTransport({
				fetch: (path, init) => fetch(path, init),
				token: accessToken,
				onExpired() {
					auth.expired = true;
				},
				onSecondFactor() {
					auth.needsCode = true;
					clearAccount();
				}
			});
			configureAccount({
				json: transport.json,
				request: transport.request,
				signOut: (scope) => signOut(scope),
				signInAnonymously
			});
			const { data } = await client.auth.getSession();
			auth.session = data.session;
			auth.available = true;
			// The callback only records state; calling the client from inside it would deadlock.
			client.auth.onAuthStateChange((event, session) => {
				const before = auth.session?.user?.id;
				if (event === 'PASSWORD_RECOVERY') auth.recovery = true;
				if (!session) {
					auth.recovery = false;
					auth.needsCode = false;
				}
				// A session that replaces an expired one may belong to the same user, but what
				// was loaded while the token was refused is empty, so it is loaded again.
				const recovered = !!session && auth.expired;
				auth.session = session;
				if (session) auth.expired = false;
				if (recovered || before !== session?.user?.id) {
					clearAccount();
					invalidateViews({ remount: true });
					if (session && signingIn === 0) setTimeout(settle, 0);
				}
				for (const fn of sessionListeners) fn(session);
			});
			await settle();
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

function fail(error) {
	if (!error) return;
	if (/fetch/i.test(error.name ?? '') || error.message === 'Failed to fetch') {
		throw new Error('errors.signInUnreachable');
	}
	throw new Error(error.message);
}

/** A password's problem in words, or null when it may be used. */
export function passwordProblem(password) {
	return password.length < MIN_PASSWORD_LENGTH ? 'errors.passwordTooShort' : null;
}

/** Runs a sign-in step that loads the account itself, so the session change it causes does not. */
async function explicitSignIn(step) {
	signingIn += 1;
	try {
		await step();
	} finally {
		signingIn -= 1;
	}
}

/**
 * Sign in with email and password. A refused sign-in is reported with one fixed message whether
 * the email or the password is wrong, so the answer does not reveal which emails have accounts.
 * Resolves once the account is loaded, or `auth.needsCode` says the code is still to be entered.
 * @param {string} email
 * @param {string} password
 */
export async function signIn(email, password) {
	await initAuth();
	await explicitSignIn(async () => {
		const { error } = await client.auth.signInWithPassword({ email, password });
		if (error?.code === 'invalid_credentials') throw new Error(WRONG_CREDENTIALS);
		fail(error);
		await settle();
	});
}

/** @returns {Promise<{needsConfirmation: boolean}>} */
export async function signUp(email, password) {
	await initAuth();
	// A sandbox's session cannot become the new account's: the sandbox is left behind first.
	if (isSandbox()) await signOut('local');
	let session = null;
	await explicitSignIn(async () => {
		const { data, error } = await client.auth.signUp({ email, password });
		fail(error);
		session = data.session;
		if (session) await settle();
	});
	return { needsConfirmation: !session };
}

/** Starts the session of a sandbox: an anonymous Supabase user. */
export async function signInAnonymously() {
	await initAuth();
	if (!client) throw new Error('errors.accountsNotAvailable');
	// The caller loads the account when this resolves.
	await explicitSignIn(async () => fail((await client.auth.signInAnonymously()).error));
}

/**
 * Sets the signed-in user's password. With `tolerateSame`, a refusal because the password is
 * already the current one counts as success (a recovery that repeats the same password).
 */
export async function updatePassword(password, { tolerateSame = false } = {}) {
	await initAuth();
	const { error } = await client.auth.updateUser({ password });
	if (tolerateSame && error?.code === 'same_password') return;
	fail(error);
}

/** Emails a password-recovery link that opens `/login/reset`. */
export async function sendRecoveryEmail(email) {
	await initAuth();
	fail((await client.auth.resetPasswordForEmail(email, { redirectTo: `${location.origin}/login/reset` })).error);
}

/**
 * Ends the session. `'global'` ends the user's sessions on every device, `'local'` only this one.
 * @param {'global' | 'local'} [scope]
 */
export async function signOut(scope = 'local') {
	await initAuth();
	if (client) fail((await client.auth.signOut({ scope })).error);
}

// --- Second factor: an authenticator app (TOTP) -----------------------------------------------

/** The verified authenticator apps of the signed-in user. @returns {Promise<{id: string, name: string}[]>} */
export async function listFactors() {
	await initAuth();
	const { data, error } = await client.auth.mfa.listFactors();
	fail(error);
	return (data?.totp ?? []).map((f) => ({ id: f.id, name: f.friendly_name || 'errors.authenticatorApp' }));
}

/**
 * Begins enrolling an authenticator app. Resolves with the factor's id, the QR code as an image
 * URL and the secret to type in by hand; the factor counts only after `confirmEnrollment`.
 * @returns {Promise<{factorId: string, qrCode: string, secret: string}>}
 */
export async function startEnrollment() {
	await initAuth();
	// An enrollment that was never confirmed would make a new one fail on its name.
	const { data: factors } = await client.auth.mfa.listFactors();
	for (const stale of factors?.all?.filter((f) => f.status === 'unverified') ?? []) {
		await client.auth.mfa.unenroll({ factorId: stale.id });
	}
	const { data, error } = await client.auth.mfa.enroll({ factorType: 'totp', friendlyName: FACTOR_NAME });
	fail(error);
	return { factorId: data.id, qrCode: data.totp.qr_code, secret: data.totp.secret };
}

/** Challenges `factorId` and verifies `code` against the challenge. */
async function proveCode(factorId, code) {
	const { data: challenge, error } = await client.auth.mfa.challenge({ factorId });
	fail(error);
	const { error: wrong } = await client.auth.mfa.verify({ factorId, challengeId: challenge.id, code: code.trim() });
	if (wrong) {
		if (wrong.code === 'mfa_verification_failed') throw new Error(WRONG_CODE);
		fail(wrong);
	}
}

/** Confirms the enrollment begun by `startEnrollment` with the first code. */
export async function confirmEnrollment(factorId, code) {
	await initAuth();
	await proveCode(factorId, code);
}

/** Enters the code of the user's authenticator app for the current session, then loads the account. */
export async function verifyCode(code) {
	await initAuth();
	const { data, error } = await client.auth.mfa.listFactors();
	fail(error);
	const factor = data?.totp?.[0];
	if (!factor) throw new Error('errors.noAuthenticator');
	await proveCode(factor.id, code);
	auth.needsCode = false;
	await settle();
}

/** Removes an authenticator app. */
export async function removeFactor(factorId) {
	await initAuth();
	fail((await client.auth.mfa.unenroll({ factorId })).error);
}
