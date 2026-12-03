/**
 * Data access for every view. Views call `getJson(name)` with an endpoint name (a key of
 * ROUTES in backend/main.py, for example 'snapshot' or 'holdings/treemap') and never call
 * fetch() themselves.
 *
 * PUBLIC_DATA_MODE picks the source:
 * - `static` (default): /data/<name>.json, written by scripts/export_static.py from the same
 *   engine functions the API calls. No backend is needed; this is the public demo build.
 * - `live`: /api/<name>, served by the FastAPI backend (proxied to 127.0.0.1:5001 by the
 *   Vite dev server).
 */

import { env } from '$env/dynamic/public';

export const DATA_MODE = env.PUBLIC_DATA_MODE === 'live' ? 'live' : 'static';

function urlFor(name) {
	return DATA_MODE === 'live' ? `/api/${name}` : `/data/${name}.json`;
}

/**
 * Fetch one endpoint as JSON. Throws on a non-2xx response.
 * @param {string} name - endpoint name without the /api prefix
 * @returns {Promise<any>}
 */
export async function getJson(name) {
	const r = await fetch(urlFor(name));
	if (!r.ok) throw new Error(`Data error ${r.status} on ${name}`);
	return r.json();
}
