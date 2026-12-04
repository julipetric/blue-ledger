// The request layer of `/api/me/*` that does not depend on the browser session: failures as
// `ApiError`s with messages to show, and `GET /api/me` read so that "this account has no vault"
// is only ever the answer of a successful response.

/** A failed API call; `messages` are shown to the person as they are. */
export class ApiError extends Error {
	/**
	 * @param {number} status 0 when no response arrived
	 * @param {string[]} messages
	 */
	constructor(status, messages) {
		super(messages.join(' '));
		this.status = status;
		this.messages = messages;
	}
}

/** Shown when the server did not answer usefully (network failure, 5xx, 429); the call may be retried. */
export const SERVER_UNREACHABLE = 'Could not reach the server. Try again.';

const messageOf = (m) => (typeof m === 'string' ? m : (m?.msg ?? 'The request was rejected.'));

/** Messages of a 422 body: `{detail: [...]}` or `{errors: [...]}`. */
export function rejectionMessages(body) {
	const list = body?.detail ?? body?.errors;
	if (Array.isArray(list) && list.length > 0) return list.map(messageOf);
	if (typeof list === 'string') return [list];
	return ['The request was rejected.'];
}

/**
 * Sends a request with a JSON body and parses the answer.
 * @param {(init: RequestInit) => Promise<Response>} send performs the request
 * @param {{method?: string, json?: any}} [options]
 * @param {{onUnavailable?: () => void}} [hooks] called for a 503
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
	if (res.status === 401) throw new ApiError(401, ['Your session expired. Sign in again.']);
	if (res.status === 409) throw new ApiError(409, ['The data changed in another session. Reload and try again.']);
	if (res.status === 429) throw new ApiError(429, [SERVER_UNREACHABLE]);
	if (res.status === 503) {
		hooks.onUnavailable?.();
		throw new ApiError(503, ['Accounts are unavailable right now. Showing the demo portfolio.']);
	}
	if (res.status === 413) throw new ApiError(413, ['That is larger than the server accepts.']);
	if (res.status === 422) throw new ApiError(422, rejectionMessages(body));
	if (res.status >= 500) throw new ApiError(res.status, [SERVER_UNREACHABLE]);
	throw new ApiError(res.status, [`The request failed (${res.status}).`]);
}

/**
 * Reads `GET /api/me`. Resolves only for a 200 answer of the documented shape: `vault` is null
 * exactly when the server says the account has none. Anything else throws, so a failed read can
 * never be mistaken for an account without a vault.
 * @param {(path: string) => Promise<any>} request returns the parsed body of a 2xx answer
 * @returns {Promise<{user: {id: string, email: string}, vault: object | null}>}
 * @throws {ApiError}
 */
export async function fetchMe(request) {
	const me = await request('/api/me');
	const malformed = () => new ApiError(502, [SERVER_UNREACHABLE]);
	if (!me || typeof me !== 'object' || typeof me.user?.id !== 'string') throw malformed();
	if (me.vault === null) return { user: me.user, vault: null };
	if (!me.vault || typeof me.vault !== 'object' || typeof me.vault.wrapped_key !== 'string') throw malformed();
	return { user: me.user, vault: me.vault };
}
