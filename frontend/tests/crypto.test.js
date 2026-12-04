import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
	KDF,
	DecryptError,
	deriveKeys,
	newUserKey,
	wrapUserKey,
	unwrapUserKey,
	keyAad,
	encryptJson,
	decryptJson,
	encryptText,
	decryptText,
	fromBase64Url
} from '../src/lib/crypto.js';

const EMAIL = 'ana@example.com';
const PASSWORD = 'correct horse battery staple';
// Reference values computed independently with argon2-cffi and hmac/hashlib (HKDF-SHA256,
// empty salt): Argon2id(m=65536, t=3, p=1, 32 bytes, salt=SHA-256("blue-ledger:" + email)).
const AUTH_SECRET = 'H0Tr-fvJTJZTy-SopB-Lvb239yH2JMHWY6RNH8UpfcU';
const WRAP_KEY_HEX = 'b4e59c6d2fe0d90bcc32c22f85e43be742420d582be34c8b436648bd8fe8fd20';

const hex = (bytes) => Buffer.from(bytes).toString('hex');
const AAD = 'user-1:book';
const KEY_AAD = 'user-1:key';

test('KDF parameters are the documented constants', () => {
	assert.deepEqual({ ...KDF }, { alg: 'argon2id', m: 65536, t: 3, p: 1, v: 1 });
});

test('deriveKeys matches the independent reference and normalises the email', async () => {
	const { authSecret, wrapKey } = await deriveKeys('  Ana@Example.COM ', PASSWORD);
	assert.equal(authSecret, AUTH_SECRET);
	// The wrapping key is not extractable: prove it equals the reference by opening a blob
	// sealed with the reference bytes.
	const reference = await crypto.subtle.importKey('raw', Buffer.from(WRAP_KEY_HEX, 'hex'), 'AES-GCM', false, [
		'encrypt',
		'decrypt'
	]);
	const userKey = await newUserKey();
	const wrapped = await wrapUserKey(userKey, wrapKey, KEY_AAD);
	const opened = await unwrapUserKey(wrapped, reference, KEY_AAD);
	assert.equal(
		hex(await crypto.subtle.exportKey('raw', opened)),
		hex(await crypto.subtle.exportKey('raw', userKey))
	);
	assert.equal(wrapKey.extractable, false);
});

test('changing the email or the password changes both secrets', async () => {
	const base = await deriveKeys(EMAIL, PASSWORD);
	const otherEmail = await deriveKeys('bo@example.com', PASSWORD);
	const otherPassword = await deriveKeys(EMAIL, PASSWORD + '!');
	assert.notEqual(otherEmail.authSecret, base.authSecret);
	assert.notEqual(otherPassword.authSecret, base.authSecret);
	const userKey = await newUserKey();
	const wrapped = await wrapUserKey(userKey, base.wrapKey, KEY_AAD);
	for (const other of [otherEmail, otherPassword]) {
		await assert.rejects(unwrapUserKey(wrapped, other.wrapKey, KEY_AAD), DecryptError);
	}
});

test('the auth secret is 32 base64url bytes and never equals or contains the password', async () => {
	const password = 'AAAA-aaaa_0123';
	const { authSecret } = await deriveKeys(EMAIL, password);
	assert.match(authSecret, /^[A-Za-z0-9_-]{43}$/);
	assert.equal(fromBase64Url(authSecret).length, 32);
	assert.notEqual(authSecret, password);
	assert.ok(!authSecret.includes(password));
	assert.ok(!authSecret.toLowerCase().includes(password.toLowerCase()));
});

test('user key wrap round-trips and rejects a wrong wrapping key', async () => {
	const { wrapKey } = await deriveKeys(EMAIL, PASSWORD);
	const userKey = await newUserKey();
	const wrapped = await wrapUserKey(userKey, wrapKey, KEY_AAD);
	assert.match(wrapped, /^v1\.[A-Za-z0-9_-]+$/);
	const again = await unwrapUserKey(wrapped, wrapKey, KEY_AAD);
	assert.equal(
		hex(await crypto.subtle.exportKey('raw', again)),
		hex(await crypto.subtle.exportKey('raw', userKey))
	);
	const wrong = await deriveKeys(EMAIL, 'another password');
	await assert.rejects(unwrapUserKey(wrapped, wrong.wrapKey, KEY_AAD), DecryptError);
});

test('JSON and text round-trip', async () => {
	const key = await newUserKey();
	const value = { a: [1, 2, { b: 'ñandú €' }], n: null };
	assert.deepEqual(await decryptJson(await encryptJson(value, key, AAD), key, AAD), value);
	const text = '2026-01-01 open Assets:Cash\n';
	assert.equal(await decryptText(await encryptText(text, key, AAD), key, AAD), text);
	assert.equal(await decryptText(await encryptText('', key, AAD), key, AAD), '');
});

test('wrong key, wrong aad, tampering and malformed blobs throw DecryptError', async () => {
	const key = await newUserKey();
	const other = await newUserKey();
	const blob = await encryptJson({ x: 1 }, key, AAD);
	await assert.rejects(decryptJson(blob, other, AAD), DecryptError);
	await assert.rejects(decryptJson(blob, key, 'user-2:book'), DecryptError);
	await assert.rejects(decryptJson(blob, key, 'user-1:settings'), DecryptError);

	const raw = Buffer.from(fromBase64Url(blob.slice(3)));
	for (const index of [0, 11, 12, raw.length - 1]) {
		const damaged = Buffer.from(raw);
		damaged[index] ^= 1;
		await assert.rejects(decryptJson('v1.' + damaged.toString('base64url'), key, AAD), DecryptError);
	}
	for (const bad of ['', 'v1.', 'v1.AAAA', 'v2.' + blob.slice(3), blob.slice(3), 'v1.***', null, 42]) {
		await assert.rejects(decryptJson(bad, key, AAD), DecryptError);
	}
});

test('a blob decrypted as JSON must hold JSON', async () => {
	const key = await newUserKey();
	const blob = await encryptText('not json {', key, AAD);
	await assert.rejects(decryptJson(blob, key, AAD), DecryptError);
});

test('every encryption uses a fresh IV', async () => {
	const key = await newUserKey();
	const ivs = new Set();
	for (let i = 0; i < 200; i++) {
		const blob = await encryptText('same', key, AAD);
		ivs.add(Buffer.from(fromBase64Url(blob.slice(3))).subarray(0, 12).toString('hex'));
	}
	assert.equal(ivs.size, 200);
	const a = await encryptText('same', key, AAD);
	const b = await encryptText('same', key, AAD);
	assert.notEqual(a, b);
});

test('a wrapped user key is bound to its user: another id or purpose does not open it', async () => {
	const { wrapKey } = await deriveKeys(EMAIL, PASSWORD);
	const userKey = await newUserKey();
	const wrapped = await wrapUserKey(userKey, wrapKey, keyAad('user-1'));
	assert.equal(keyAad('user-1'), 'user-1:key');
	await assert.rejects(unwrapUserKey(wrapped, wrapKey, keyAad('user-2')), DecryptError);
	await assert.rejects(unwrapUserKey(wrapped, wrapKey, 'user-1:book'), DecryptError);
	await assert.rejects(() => wrapUserKey(userKey, wrapKey), TypeError);
	await assert.rejects(() => unwrapUserKey(wrapped, wrapKey, ''), TypeError);
});
