/**
 * Data access for every view. Views call `getJson(name)` with an endpoint name (a key of
 * ROUTES in backend/main.py, for example 'snapshot' or 'holdings/treemap') and never call
 * fetch() themselves.
 *
 * Where a view's data comes from, in order:
 * 1. Signed in with a book: the person's own views, `GET /api/me/views` (`{version, views}`,
 *    every view except `history`). The bundle is fetched once and shared by every view until
 *    the book or the settings change.
 * 2. A settings document saved in this browser: the views computed from it by
 *    `POST /api/compute`. When the compute endpoint cannot be reached, or rejects the saved
 *    document, the demo data is shown and `settingsState` says why.
 * 3. Otherwise the demo data. PUBLIC_DATA_MODE picks how it is served:
 *    - `static` (default): /data/<name>.json, written by scripts/export_static.py from the
 *      same engine functions the API calls. No backend is needed.
 *    - `live`: /api/<name>, served by the FastAPI backend (proxied to 127.0.0.1:5001 by the
 *      Vite dev server).
 *
 * `history` is not part of a person's bundle; no view reads it.
 */

import { env } from '$env/dynamic/public';
import { auth, account, initAuth, isSignedIn, loadAccount, authJson } from './auth.svelte.js';
import { computedViews, savedDocument } from './settings.svelte.js';
import { store } from './revision.svelte.js';

export const DATA_MODE = env.PUBLIC_DATA_MODE === 'live' ? 'live' : 'static';

function urlFor(name) {
	return DATA_MODE === 'live' ? `/api/${name}` : `/data/${name}.json`;
}

/**
 * Fetch one demo endpoint as JSON, ignoring accounts and saved settings. Throws on a non-2xx
 * response.
 * @param {string} name - endpoint name without the /api prefix
 * @returns {Promise<any>}
 */
export async function plainJson(name) {
	const r = await fetch(urlFor(name));
	if (!r.ok) throw new Error(`Data error ${r.status} on ${name}`);
	return r.json();
}

function cached(key, make) {
	if (store.entry?.key !== key) {
		const promise = make();
		const entry = { key, promise };
		store.entry = entry;
		promise.catch(() => {
			if (store.entry === entry) store.entry = null;
		});
	}
	return store.entry.promise;
}

/** The bundle of views to read from, or null to read the demo data per view. */
async function currentBundle() {
	await initAuth();
	if (isSignedIn()) {
		await loadAccount();
		if (isSignedIn() && account.book) {
			const id = auth.session.user.id;
			const { views } = await cached(`account:${id}`, () => authJson('/api/me/views'));
			return { views, own: true };
		}
	}
	const doc = savedDocument();
	if (doc !== null) {
		const views = await cached(`compute:${JSON.stringify(doc)}`, () => computedViews(doc));
		if (views) return { views, own: false };
	}
	return null;
}

/**
 * Fetch one endpoint as JSON. Throws on a failure.
 * @param {string} name - endpoint name without the /api prefix
 * @returns {Promise<any>}
 */
export async function getJson(name) {
	const bundle = await currentBundle();
	if (bundle && name in bundle.views) return bundle.views[name];
	if (bundle?.own) throw new Error(`The ${name} view is not available for your portfolio.`);
	return plainJson(name);
}

/**
 * Load several endpoints in parallel. Resolves to an object keyed by endpoint name; rejects
 * with the first failure.
 * @param {string[]} names
 * @returns {Promise<Record<string, any>>}
 */
export async function getAll(names) {
	const values = await Promise.all(names.map(getJson));
	return Object.fromEntries(names.map((n, i) => [n, values[i]]));
}
