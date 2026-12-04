/**
 * Which data the views are showing, and when it has to be fetched again.
 *
 * `store.entry` holds the one views bundle that is current (see api.js). `revision.n` is the
 * key of the page area in +layout.svelte: raising it re-mounts the open page, so a change of
 * account or settings reloads what is on screen.
 */

export const revision = $state({ n: 0 });

/** @type {{entry: {key: string, promise: Promise<any>} | null}} */
export const store = { entry: null };

/**
 * Drop the cached bundle so the next read fetches it again.
 * @param {{remount?: boolean}} [options] - also re-mount the open page
 */
export function invalidateViews({ remount = false } = {}) {
	store.entry = null;
	if (remount) revision.n += 1;
}
