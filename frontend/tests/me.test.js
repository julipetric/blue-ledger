import { test, afterEach } from 'node:test';
import assert from 'node:assert/strict';
import { ApiError, SERVER_UNREACHABLE, fetchMe, requestJson } from '../src/lib/me.js';

const realFetch = globalThis.fetch;
afterEach(() => {
	globalThis.fetch = realFetch;
});

const json = (status, body) => new Response(body === undefined ? null : JSON.stringify(body), { status });
const load = () => fetchMe((path, options) => requestJson((init) => fetch(path, init), options));

const USER = { id: 'u1', email: 'ana@example.com' };
const VAULT = { kdf: {}, wrapped_key: 'v1.abc', previous_wrapped_key: null, book_version: 0, book_bytes: 0 };

test('200 with a vault resolves with the vault', async () => {
	globalThis.fetch = async () => json(200, { user: USER, vault: VAULT });
	assert.deepEqual(await load(), { user: USER, vault: VAULT });
});

test('200 with vault null is the only answer that means "no vault"', async () => {
	globalThis.fetch = async () => json(200, { user: USER, vault: null });
	assert.deepEqual(await load(), { user: USER, vault: null });
});

async function rejection(fetcher) {
	globalThis.fetch = fetcher;
	try {
		await load();
	} catch (e) {
		assert.ok(e instanceof ApiError);
		return e;
	}
	assert.fail('loading should have thrown');
}

test('a network error throws and is retryable', async () => {
	const e = await rejection(async () => {
		throw new TypeError('Failed to fetch');
	});
	assert.equal(e.status, 0);
	assert.equal(e.message, SERVER_UNREACHABLE);
});

test('500, 502 and 429 throw with the retry message', async () => {
	for (const status of [500, 502, 429]) {
		const e = await rejection(async () => json(status, { detail: 'x' }));
		assert.equal(e.status, status);
		assert.equal(e.message, SERVER_UNREACHABLE);
	}
});

test('401, 403 and 404 throw instead of reporting no vault', async () => {
	for (const status of [401, 403, 404]) {
		const e = await rejection(async () => json(status, { detail: 'no' }));
		assert.equal(e.status, status);
	}
});

test('a 200 answer of the wrong shape throws', async () => {
	for (const body of [null, {}, { user: USER }, { user: USER, vault: {} }, { user: USER, vault: 'x' }, { vault: null }]) {
		const e = await rejection(async () => json(200, body));
		assert.equal(e.message, SERVER_UNREACHABLE);
	}
	const e = await rejection(async () => new Response('not json', { status: 200 }));
	assert.equal(e.message, SERVER_UNREACHABLE);
	const e2 = await rejection(async () => json(204));
	assert.equal(e2.message, SERVER_UNREACHABLE);
});

test('503 raises the unavailable hook', async () => {
	let called = false;
	globalThis.fetch = async () => json(503, {});
	await assert.rejects(
		requestJson((init) => fetch('/x', init), {}, { onUnavailable: () => (called = true) }),
		ApiError
	);
	assert.ok(called);
});
