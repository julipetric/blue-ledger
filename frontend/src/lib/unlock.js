// What to do with the stored vault when a password is entered.
//
// A password change is not one atomic step: the new wrapped key is stored first, the sign-in
// secret is updated next, and the stored key is finalised last. `previous_wrapped_key` keeps the
// old wrapped key for the time in between, so whichever password still signs in also opens the
// vault:
//
//   - `wrapped_key` opens with the password: the stored key is the one in use. Any leftover
//     `previous_wrapped_key` is a finished change that was not tidied up, and is cleared.
//   - `wrapped_key` does not open but `previous_wrapped_key` does: the password change never
//     reached the sign-in secret, so the old wrapped key is put back.
//   - neither opens: the password is wrong.

import { DecryptError, unwrapUserKey } from './crypto.js';

/**
 * The action for a stored vault, given which of its wrapped keys the password opens.
 * @param {{wrapped_key: string, previous_wrapped_key?: string | null}} stored
 * @param {{current: boolean, previous: boolean}} opens
 * @returns {'open' | 'open-and-clear' | 'restore-previous' | 'wrong-password'}
 */
export function decideUnlock(stored, opens) {
	const hasPrevious = typeof stored.previous_wrapped_key === 'string' && stored.previous_wrapped_key !== '';
	if (opens.current) return hasPrevious ? 'open-and-clear' : 'open';
	if (hasPrevious && opens.previous) return 'restore-previous';
	return 'wrong-password';
}

async function tryUnwrap(wrapped, wrapKey, aad) {
	try {
		return await unwrapUserKey(wrapped, wrapKey, aad);
	} catch (e) {
		if (e instanceof DecryptError) return null;
		throw e;
	}
}

/**
 * Tries the wrapping key on the stored wrapped keys.
 * @param {{wrapped_key: string, previous_wrapped_key?: string | null}} stored
 * @param {CryptoKey} wrapKey
 * @param {string} aad `${userId}:key`
 * @returns {Promise<{action: ReturnType<typeof decideUnlock>, key: CryptoKey | null}>}
 */
export async function planUnlock(stored, wrapKey, aad) {
	const current = await tryUnwrap(stored.wrapped_key, wrapKey, aad);
	if (current) return { action: decideUnlock(stored, { current: true, previous: false }), key: current };
	const hasPrevious = typeof stored.previous_wrapped_key === 'string' && stored.previous_wrapped_key !== '';
	const previous = hasPrevious ? await tryUnwrap(stored.previous_wrapped_key, wrapKey, aad) : null;
	return { action: decideUnlock(stored, { current: false, previous: !!previous }), key: previous };
}
