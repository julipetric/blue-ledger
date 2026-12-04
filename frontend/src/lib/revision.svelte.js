/**
 * When the page on screen has to load its data again.
 *
 * `revision.n` is the key of the page area in +layout.svelte: raising it re-mounts the open
 * page, so a change of account, portfolio or settings reloads what is on screen.
 */

export const revision = $state({ n: 0 });

/** The one demo bundle computed from the settings saved in this browser (see api.js). */
/** @type {{entry: {key: string, promise: Promise<any>} | null}} */
export const store = { entry: null };

/**
 * Called when what the views show may have changed.
 * @param {{remount?: boolean}} [options] - also re-mount the open page
 */
export function invalidateViews({ remount = false } = {}) {
	store.entry = null;
	if (remount) revision.n += 1;
}
