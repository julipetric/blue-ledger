// Key scheme and blob format of zero-knowledge mode. Everything here runs in the browser and
// uses only WebCrypto plus Argon2id from hash-wasm; no key material is ever sent anywhere.
//
//   password, email --Argon2id--> master key (32 bytes, never stored)
//     master key --HKDF "blue-ledger auth"--> auth secret   (the Supabase password)
//     master key --HKDF "blue-ledger wrap"--> wrapping key  (AES-256-GCM)
//   user key: 32 random bytes (AES-256-GCM), stored only wrapped by the wrapping key.
//
// Every stored blob is `v1.` + base64url(12-byte IV || AES-GCM ciphertext) with additional
// authenticated data `${userId}:${purpose}` (`book`, `settings`, `key`), so a blob cannot be
// replayed for another user or purpose; the wrapped user key is bound the same way.

import { argon2id } from 'hash-wasm';

/** Argon2id parameters; stored next to the wrapped key so later clients can recognise them. */
export const KDF = Object.freeze({ alg: 'argon2id', m: 65536, t: 3, p: 1, v: 1 });

const VERSION = 'v1';
const IV_BYTES = 12;
const KEY_BYTES = 32;
const SALT_PREFIX = 'blue-ledger:';
const INFO_AUTH = 'blue-ledger auth';
const INFO_WRAP = 'blue-ledger wrap';

const enc = new TextEncoder();
const dec = new TextDecoder('utf-8', { fatal: true });

/** Raised for every failure to open a blob or a wrapped key: bad key, wrong AAD, tampering, malformed input. */
export class DecryptError extends Error {
	constructor(message = 'Could not decrypt: wrong key, wrong context or damaged data') {
		super(message);
		this.name = 'DecryptError';
	}
}

/** @param {Uint8Array} bytes */
export function toBase64Url(bytes) {
	let bin = '';
	for (let i = 0; i < bytes.length; i += 0x8000) {
		bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
	}
	return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

/** @param {string} text @returns {Uint8Array} */
export function fromBase64Url(text) {
	if (!/^[A-Za-z0-9_-]*$/.test(text) || text.length % 4 === 1) {
		throw new DecryptError('Malformed base64url');
	}
	const bin = atob(text.replace(/-/g, '+').replace(/_/g, '/'));
	const out = new Uint8Array(bin.length);
	for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
	return out;
}

async function hkdf(master, info, bytes) {
	const base = await crypto.subtle.importKey('raw', master, 'HKDF', false, ['deriveBits']);
	const bits = await crypto.subtle.deriveBits(
		{ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: enc.encode(info) },
		base,
		bytes * 8
	);
	return new Uint8Array(bits);
}

/**
 * Derives the two secrets of an account from its credentials. The salt is
 * SHA-256("blue-ledger:" + trimmed, lower-cased email).
 * @param {string} email
 * @param {string} password
 * @returns {Promise<{authSecret: string, wrapKey: CryptoKey}>}
 */
export async function deriveKeys(email, password) {
	const salt = new Uint8Array(
		await crypto.subtle.digest('SHA-256', enc.encode(SALT_PREFIX + email.trim().toLowerCase()))
	);
	const master = await argon2id({
		password,
		salt,
		parallelism: KDF.p,
		iterations: KDF.t,
		memorySize: KDF.m,
		hashLength: KEY_BYTES,
		outputType: 'binary'
	});
	const authSecret = toBase64Url(await hkdf(master, INFO_AUTH, KEY_BYTES));
	const wrapBytes = await hkdf(master, INFO_WRAP, KEY_BYTES);
	master.fill(0);
	const wrapKey = await crypto.subtle.importKey('raw', wrapBytes, 'AES-GCM', false, [
		'encrypt',
		'decrypt'
	]);
	wrapBytes.fill(0);
	return { authSecret, wrapKey };
}

/** A fresh random user key (AES-256-GCM, extractable so it can be re-wrapped on a password change). */
export function newUserKey() {
	return crypto.subtle.importKey('raw', crypto.getRandomValues(new Uint8Array(KEY_BYTES)), 'AES-GCM', true, [
		'encrypt',
		'decrypt'
	]);
}

async function seal(key, plaintext, aad) {
	const iv = crypto.getRandomValues(new Uint8Array(IV_BYTES));
	const params = { name: 'AES-GCM', iv };
	if (aad !== undefined) params.additionalData = enc.encode(aad);
	const ct = new Uint8Array(await crypto.subtle.encrypt(params, key, plaintext));
	const out = new Uint8Array(IV_BYTES + ct.length);
	out.set(iv);
	out.set(ct, IV_BYTES);
	return `${VERSION}.${toBase64Url(out)}`;
}

async function open(key, blob, aad) {
	if (typeof blob !== 'string' || !blob.startsWith(`${VERSION}.`)) throw new DecryptError();
	const raw = fromBase64Url(blob.slice(VERSION.length + 1));
	if (raw.length < IV_BYTES + 16) throw new DecryptError();
	const params = { name: 'AES-GCM', iv: raw.subarray(0, IV_BYTES) };
	if (aad !== undefined) params.additionalData = enc.encode(aad);
	try {
		return new Uint8Array(await crypto.subtle.decrypt(params, key, raw.subarray(IV_BYTES)));
	} catch {
		throw new DecryptError();
	}
}

/** The authenticated data of a wrapped user key. */
export const keyAad = (userId) => `${userId}:key`;

function requireAad(aad) {
	if (typeof aad !== 'string' || aad.length === 0) throw new TypeError('A wrapped key needs its authenticated data');
}

/**
 * Wraps the user key with the wrapping key.
 * @param {string} aad `${userId}:key`
 * @returns {Promise<string>} a `v1.` blob
 */
export async function wrapUserKey(userKey, wrapKey, aad) {
	requireAad(aad);
	return seal(wrapKey, new Uint8Array(await crypto.subtle.exportKey('raw', userKey)), aad);
}

/**
 * Opens a wrapped user key; throws DecryptError when the wrapping key or the authenticated
 * data is wrong.
 * @param {string} aad `${userId}:key`
 */
export async function unwrapUserKey(wrapped, wrapKey, aad) {
	requireAad(aad);
	const raw = await open(wrapKey, wrapped, aad);
	if (raw.length !== KEY_BYTES) throw new DecryptError();
	return crypto.subtle.importKey('raw', raw, 'AES-GCM', true, ['encrypt', 'decrypt']);
}

/** @param {string} text @param {CryptoKey} userKey @param {string} aad `${userId}:${purpose}` */
export function encryptText(text, userKey, aad) {
	return seal(userKey, enc.encode(text), aad);
}

/** @returns {Promise<string>} */
export async function decryptText(blob, userKey, aad) {
	const bytes = await open(userKey, blob, aad);
	try {
		return dec.decode(bytes);
	} catch {
		throw new DecryptError();
	}
}

/** @param {unknown} value JSON-serialisable */
export function encryptJson(value, userKey, aad) {
	return encryptText(JSON.stringify(value), userKey, aad);
}

export async function decryptJson(blob, userKey, aad) {
	const text = await decryptText(blob, userKey, aad);
	try {
		return JSON.parse(text);
	} catch {
		throw new DecryptError();
	}
}
