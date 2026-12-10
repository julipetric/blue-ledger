// The request layer of `/api/me/*` that does not depend on the browser session: the bearer
// token on every request, failures as `ApiError`s with messages to show, and JSON bodies in
// and out.
//
// A message meant for display is a catalog key (`errors.*`, see locales/<locale>/errors.js);
// the view that shows it passes it through `tm()`, which translates keys and leaves text the
// server wrote as it is. This module stays free of the reactive i18n state so node tests can
// import it.

/** A failed API call; `messages` are catalog keys or server text, shown through `tm()`. */
export class ApiError extends Error {
	/**
	 * @param {number} status 0 when no response arrived
	 * @param {string[]} messages
	 * @param {string} [code] `second-factor` when the account asks for its authenticator code
	 */
	constructor(status, messages, code) {
		super(messages.join(' '));
		this.status = status;
		this.messages = messages;
		this.code = code;
	}
}

/** Shown when the server did not answer usefully (network failure, 5xx); the call may be retried. */
export const SERVER_UNREACHABLE = 'errors.serverUnreachable';

/** What the API answers (401) to a token obtained without the second factor of an account that has one. */
export const SECOND_FACTOR = 'Enter the code from your authenticator app.';

/** Shown when the account asks for its authenticator code. */
export const SECOND_FACTOR_MESSAGE = 'errors.secondFactor';

/** What the API answers (503) when it has no database: accounts do not exist on this server. */
export const NOT_CONFIGURED = 'accounts are not configured on this server';

/** The `code` of the `ApiError` for a 503 that says accounts do not exist on this server. */
export const ACCOUNTS_NOT_CONFIGURED = 'not-configured';

/** What the API answers (503) to an account deletion when the server has no means to erase accounts. */
export const DELETION_NOT_CONFIGURED = 'account deletion is not configured on this server';

/** The `code` of the `ApiError` for a 503 that says this server cannot delete accounts. */
export const DELETION_NOT_CONFIGURED_CODE = 'deletion-not-configured';

/** Shown when the server cannot delete accounts at all; nothing was deleted and retrying does not help. */
export const DELETION_UNAVAILABLE = 'errors.deletionUnavailable';

/** Shown when the account itself cannot be read: the pages fall back to the demo portfolio. */
export const ACCOUNTS_UNAVAILABLE = 'errors.accountsUnavailable';

/** Shown for a 503 on any other request: that request failed, the rest of the app is unaffected. */
export const TRY_AGAIN = 'errors.tryAgain';

/** Shown for a 429 whose wait is short: the per-minute limit. */
export const TOO_MANY_REQUESTS = 'errors.tooManyRequests';

/** Shown for a 429 whose wait is long: a daily limit. */
export const DAILY_LIMIT = 'errors.dailyLimit';

/** The longest `Retry-After`, in seconds, that is read as the per-minute limit. */
export const PER_MINUTE_RETRY_SECONDS = 120;

/** Shown for a 422 whose body carries no message. */
export const REJECTED = 'errors.rejected';

/** Shown for an error that carries no message. */
export const SOMETHING_WENT_WRONG = 'errors.generic';

const messageOf = (m) => (typeof m === 'string' ? m : (m?.msg ?? REJECTED));

/** Messages of a 422 body: `{detail: [...]}` or `{errors: [...]}`. */
export function rejectionMessages(body) {
	const list = body?.detail ?? body?.errors;
	if (Array.isArray(list) && list.length > 0) return list.map(messageOf);
	if (typeof list === 'string') return [list];
	return [REJECTED];
}

/** The messages to show for any error. @returns {string[]} */
export function messagesOf(e) {
	if (Array.isArray(e?.messages) && e.messages.length > 0) return e.messages;
	if (Array.isArray(e?.errors) && e.errors.length > 0) return e.errors;
	return [e?.message || SOMETHING_WENT_WRONG];
}

/**
 * Sends a request with a JSON body and parses the answer.
 * @param {(init: RequestInit) => Promise<Response>} send performs the request
 * @param {{method?: string, json?: any}} [options]
 * @param {{onUnavailable?: () => void}} [hooks] called for the 503 that says accounts are not configured
 * @returns {Promise<any>} the body, or null for 204
 * @throws {ApiError} for a network failure (status 0) and every non-2xx status
 */
export async function requestJson(send, { method = 'GET', json } = {}, hooks = {}) {
	const init = { method };
	if (json !== undefined) {
		init.body = JSON.stringify(json);
		init.headers = { 'Content-Type': 'application/json' };
	}
	let res;
	try {
		res = await send(init);
	} catch {
		throw new ApiError(0, [SERVER_UNREACHABLE]);
	}
	if (res.status === 204) return null;
	const body = await res.json().catch(() => null);
	if (res.ok) return body;
	if (res.status === 401) {
		if (body?.detail === SECOND_FACTOR) throw new ApiError(401, [SECOND_FACTOR_MESSAGE], 'second-factor');
		throw new ApiError(401, ['errors.sessionExpired']);
	}
	if (res.status === 404) throw new ApiError(404, ['errors.noPortfolio']);
	if (res.status === 409) throw new ApiError(409, ['errors.dataChanged']);
	if (res.status === 429) {
		const wait = Number(res.headers.get('Retry-After'));
		const short = res.headers.get('Retry-After') !== null && Number.isFinite(wait) && wait <= PER_MINUTE_RETRY_SECONDS;
		throw new ApiError(429, [short ? TOO_MANY_REQUESTS : DAILY_LIMIT]);
	}
	if (res.status === 503) {
		if (body?.detail === NOT_CONFIGURED) {
			hooks.onUnavailable?.();
			throw new ApiError(503, [ACCOUNTS_UNAVAILABLE], ACCOUNTS_NOT_CONFIGURED);
		}
		if (body?.detail === DELETION_NOT_CONFIGURED) {
			throw new ApiError(503, [DELETION_UNAVAILABLE], DELETION_NOT_CONFIGURED_CODE);
		}
		throw new ApiError(503, [TRY_AGAIN]);
	}
	if (res.status === 413) throw new ApiError(413, ['errors.tooLarge']);
	if (res.status === 422) throw new ApiError(422, rejectionMessages(body));
	if (res.status >= 500) throw new ApiError(res.status, [SERVER_UNREACHABLE]);
	throw new ApiError(res.status, ['errors.requestFailed']);
}

/** Whether a 401 answer is the request for the authenticator code. */
async function asksForSecondFactor(res) {
	const body = await res
		.clone()
		.json()
		.catch(() => null);
	return body?.detail === SECOND_FACTOR;
}

/**
 * The sender of authenticated requests.
 *
 * Every request carries `Authorization: Bearer <token>`. A 401 makes the sender ask for a
 * refreshed token and send the request once more, since the stored token may have expired. A
 * 401 that asks for the authenticator code is not retried: a refreshed token carries the same
 * assurance level.
 * @param {{
 *   fetch: (path: string, init: RequestInit) => Promise<Response>,
 *   token: (refresh: boolean) => Promise<string | null>,
 *   onExpired?: () => void,
 *   onSecondFactor?: () => void
 * }} deps `token(true)` returns a refreshed access token; `onExpired` runs when a refreshed
 *   token is refused too; `onSecondFactor` runs when the account asks for its code
 */
export function createTransport({ fetch: send, token, onExpired, onSecondFactor }) {
	const attempt = async (path, init, refresh) => {
		const headers = new Headers(init.headers);
		const value = await token(refresh);
		if (value) headers.set('Authorization', `Bearer ${value}`);
		return send(path, { ...init, headers });
	};
	/** @param {string} path @param {RequestInit} [init] */
	async function request(path, init = {}) {
		let res = await attempt(path, init, false);
		if (res.status === 401 && !(await asksForSecondFactor(res))) {
			res = await attempt(path, init, true);
			if (res.status === 401 && !(await asksForSecondFactor(res))) onExpired?.();
		}
		if (res.status === 401 && (await asksForSecondFactor(res))) onSecondFactor?.();
		return res;
	}
	return {
		request,
		/**
		 * `request` with a JSON body and a parsed JSON answer (see `requestJson`).
		 * @param {string} path
		 * @param {{method?: string, json?: any}} [options]
		 * @param {{onUnavailable?: () => void}} [hooks]
		 */
		json: (path, options = {}, hooks = {}) => requestJson((init) => request(path, init), options, hooks)
	};
}
