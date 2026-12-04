import { test } from 'node:test';
import assert from 'node:assert/strict';
import { KDF, deriveKeys, newUserKey, wrapUserKey, encryptText, encryptJson } from '../src/lib/crypto.js';
import { BackupError, makeBackup, openBackup, parseBackup } from '../src/lib/backup.js';

const EMAIL = 'ana@example.com';
const PASSWORD = 'correct horse battery staple';
const USER = '11111111-2222-3333-4444-555555555555';

async function sample(settings = { lenses: ['USD'] }) {
	const { wrapKey } = await deriveKeys(EMAIL, PASSWORD);
	const key = await newUserKey();
	return makeBackup({
		email: EMAIL,
		userId: USER,
		kdf: KDF,
		wrappedKey: await wrapUserKey(key, wrapKey, `${USER}:key`),
		book: await encryptText('2026-01-01 open Assets:Cash USD\n', key, `${USER}:book`),
		settings: settings === null ? null : await encryptJson(settings, key, `${USER}:settings`)
	});
}

test('a backup opens with its own password and returns the book and settings', async () => {
	const { journal, settingsDoc } = await openBackup(await sample(), PASSWORD);
	assert.equal(journal, '2026-01-01 open Assets:Cash USD\n');
	assert.deepEqual(settingsDoc, { lenses: ['USD'] });
});

test('a backup without settings opens with a null document', async () => {
	assert.equal((await openBackup(await sample(null), PASSWORD)).settingsDoc, null);
});

test('a wrong password is reported as such', async () => {
	await assert.rejects(openBackup(await sample(), 'not the password'), (e) => {
		assert.ok(e instanceof BackupError);
		assert.match(e.message, /Incorrect password/);
		return true;
	});
});

test('files that are not backups are refused', () => {
	assert.throws(() => parseBackup('not json'), BackupError);
	assert.throws(() => parseBackup('{"format":"other"}'), BackupError);
	assert.throws(() => parseBackup(JSON.stringify({ format: 'blue-ledger-backup', v: 2 })), /newer version/);
});

test('a damaged book is reported as damaged', async () => {
	const file = JSON.parse(await sample());
	file.book = file.book.slice(0, -4) + 'AAAA';
	await assert.rejects(openBackup(JSON.stringify(file), PASSWORD), /damaged/);
});

test('KDF parameters stored in another key order are accepted', async () => {
	const file = JSON.parse(await sample());
	file.kdf = { v: KDF.v, t: KDF.t, p: KDF.p, m: KDF.m, alg: KDF.alg };
	assert.equal((await openBackup(JSON.stringify(file), PASSWORD)).journal, '2026-01-01 open Assets:Cash USD' + String.fromCharCode(10));
});

test('different KDF parameters are refused', async () => {
	const file = JSON.parse(await sample());
	file.kdf = { ...KDF, t: KDF.t + 1 };
	await assert.rejects(openBackup(JSON.stringify(file), PASSWORD), /key-derivation/);
});
