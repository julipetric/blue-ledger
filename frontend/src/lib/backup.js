// The encrypted backup file: the stored ciphertexts of an account together with the wrapped
// user key and the KDF parameters, so the file opens with the password it was made with and
// needs nothing from the server.
//
//   { format: "blue-ledger-backup", v: 1, email, user_id, kdf, wrapped_key, book, settings }
//
// `book` and `settings` are the `v1.` blobs as stored (`settings` is null when none exists).
// `user_id` is part of the authenticated data of every blob and of the wrapped key, so it
// travels with the file.

import { KDF, DecryptError, deriveKeys, keyAad, unwrapUserKey, decryptText, decryptJson } from './crypto.js';

export const BACKUP_FORMAT = 'blue-ledger-backup';
export const BACKUP_VERSION = 1;

/** A backup that cannot be used; the message is shown as it is. */
export class BackupError extends Error {
	constructor(message) {
		super(message);
		this.name = 'BackupError';
	}
}

/**
 * @param {{email: string, userId: string, kdf: object, wrappedKey: string, book: string, settings: string | null}} parts
 * @returns {string} the file's JSON text
 */
export function makeBackup({ email, userId, kdf, wrappedKey, book, settings }) {
	return JSON.stringify(
		{
			format: BACKUP_FORMAT,
			v: BACKUP_VERSION,
			email,
			user_id: userId,
			kdf,
			wrapped_key: wrappedKey,
			book,
			settings
		},
		null,
		2
	);
}

/** KDF records compared by value: a database may return the keys in another order. */
const sameKdf = (a) =>
	a !== null &&
	typeof a === 'object' &&
	Object.keys(a).length === Object.keys(KDF).length &&
	Object.entries(KDF).every(([key, value]) => a[key] === value);

const isText = (v) => typeof v === 'string' && v.length > 0;

/** Parses and checks the shape of a backup file. @throws {BackupError} */
export function parseBackup(text) {
	let file;
	try {
		file = JSON.parse(text);
	} catch {
		throw new BackupError('This file is not a Blue Ledger backup.');
	}
	if (file?.format !== BACKUP_FORMAT) throw new BackupError('This file is not a Blue Ledger backup.');
	if (file.v !== BACKUP_VERSION) throw new BackupError('This backup was made by a newer version of Blue Ledger.');
	if (!isText(file.email) || !isText(file.user_id) || !isText(file.wrapped_key) || !isText(file.book) || !file.kdf) {
		throw new BackupError('This backup is incomplete.');
	}
	if (file.settings !== null && !isText(file.settings)) throw new BackupError('This backup is incomplete.');
	return file;
}

/**
 * Opens a backup with the password it was made with.
 * @returns {Promise<{journal: string, settingsDoc: object | null}>}
 * @throws {BackupError} for a wrong password, damaged data or unsupported KDF parameters
 */
export async function openBackup(text, password) {
	const file = parseBackup(text);
	if (!sameKdf(file.kdf)) {
		throw new BackupError('This backup uses key-derivation settings this version cannot read.');
	}
	const { wrapKey } = await deriveKeys(file.email, password);
	let userKey;
	try {
		userKey = await unwrapUserKey(file.wrapped_key, wrapKey, keyAad(file.user_id));
	} catch (e) {
		if (e instanceof DecryptError) throw new BackupError('Incorrect password for this backup.');
		throw e;
	}
	try {
		const journal = await decryptText(file.book, userKey, `${file.user_id}:book`);
		const settingsDoc =
			file.settings === null ? null : await decryptJson(file.settings, userKey, `${file.user_id}:settings`);
		return { journal, settingsDoc };
	} catch (e) {
		if (e instanceof DecryptError) throw new BackupError('This backup is damaged.');
		throw e;
	}
}
