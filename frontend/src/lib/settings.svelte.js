/**
 * The settings document: where it is kept and how it reaches the views.
 *
 * Without an account the document lives in `localStorage` and every view is computed from it
 * by `POST /api/compute`; the demo data stays untouched. With an account the document is the
 * person's own, stored by `GET/PUT /api/me/settings`. `settingsState` reports what the
 * compute step found, so the layout can say which numbers are recomputed and why a saved
 * document is not in use.
 */

import { authJson, rejectionMessages } from './auth.svelte.js';
import { invalidateViews } from './revision.svelte.js';

export const STORAGE_KEY = 'blue-ledger-settings';

export const settingsState = $state({
	/** A saved document exists in this browser. */
	custom: false,
	/** 'idle' | 'applied' | 'rejected' | 'unreachable' */
	status: 'idle',
	messages: /** @type {string[]} */ ([])
});

/** The document saved in this browser, or null. */
export function savedDocument() {
	let doc = null;
	try {
		const raw = localStorage.getItem(STORAGE_KEY);
		doc = raw ? JSON.parse(raw) : null;
	} catch {
		doc = null;
	}
	settingsState.custom = doc !== null;
	return doc;
}

/**
 * Ask the compute endpoint for every view under `doc`.
 * @returns {Promise<{ok: true, views: Record<string, any>} | {ok: false, kind: 'rejected', messages: string[]} | {ok: false, kind: 'unreachable'}>}
 */
export async function requestCompute(doc) {
	let res;
	try {
		res = await fetch('/api/compute', {
			method: 'POST',
			headers: { 'Content-Type': 'application/json' },
			body: JSON.stringify(doc)
		});
	} catch {
		return { ok: false, kind: 'unreachable' };
	}
	if (res.status === 422 || res.status === 413) {
		const body = await res.json().catch(() => null);
		return { ok: false, kind: 'rejected', messages: rejectionMessages(body) };
	}
	const type = res.headers.get('content-type') ?? '';
	if (!res.ok || !type.includes('json')) return { ok: false, kind: 'unreachable' };
	const body = await res.json().catch(() => null);
	if (!body?.views) return { ok: false, kind: 'unreachable' };
	return { ok: true, views: body.views };
}

/**
 * The views computed from the saved document, or null when they cannot be had (the saved
 * document is rejected, or the compute endpoint is not reachable); `settingsState` says which.
 */
export async function computedViews(doc) {
	const result = await requestCompute(doc);
	if (result.ok) {
		settingsState.status = 'applied';
		settingsState.messages = [];
		return result.views;
	}
	settingsState.status = result.kind;
	settingsState.messages = result.kind === 'rejected' ? result.messages : [];
	return null;
}

/**
 * Check `doc` with the compute endpoint and, when it is accepted, save it in this browser; pages
 * opened afterwards read the recomputed views.
 * @returns {Promise<{ok: true} | {ok: false, messages: string[]}>}
 */
export async function applyDocument(doc) {
	const result = await requestCompute(doc);
	if (!result.ok) {
		return {
			ok: false,
			messages:
				result.kind === 'rejected'
					? result.messages
					: ['The compute service is not reachable from here, so settings cannot be applied. The demo data is unchanged.']
		};
	}
	localStorage.setItem(STORAGE_KEY, JSON.stringify(doc));
	settingsState.custom = true;
	settingsState.status = 'applied';
	settingsState.messages = [];
	invalidateViews();
	return { ok: true };
}

/**
 * Forget the document saved in this browser and show the demo again.
 * @param {{remount?: boolean}} [options] - also re-mount the open page, for callers that are
 *   not the settings page
 */
export function resetDocument(options = {}) {
	localStorage.removeItem(STORAGE_KEY);
	settingsState.custom = false;
	settingsState.status = 'idle';
	settingsState.messages = [];
	invalidateViews(options);
}

/** @returns {Promise<{settings: any, choices: any}>} */
export function loadAccountSettings() {
	return authJson('/api/me/settings');
}

/**
 * Store `doc` as the person's settings and reload the views.
 * @returns {Promise<{settings: any, choices: any}>}
 * @throws {import('./auth.svelte.js').ApiError} with the validation messages on 422
 */
export async function saveAccountSettings(doc) {
	const saved = await authJson('/api/me/settings', { method: 'PUT', json: doc });
	invalidateViews();
	return saved;
}
