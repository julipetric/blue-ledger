import { test } from 'node:test';
import assert from 'node:assert/strict';

const { leavesLogin } = await import('../src/lib/login.js');

const page = { ready: true, signedIn: true, sandbox: false, expired: false, busy: false, error: false };

test('a signed-in account leaves the sign-in page', () => {
	assert.equal(leavesLogin(page), true);
});

test('a sandbox stays on the sign-in page so its owner can create an account', () => {
	assert.equal(leavesLogin({ ...page, sandbox: true }), false);
});

test('nothing leaves before the session is known, without a session, on an expired one, mid-request or with an error shown', () => {
	for (const change of [{ ready: false }, { signedIn: false }, { expired: true }, { busy: true }, { error: true }]) {
		assert.equal(leavesLogin({ ...page, ...change }), false, JSON.stringify(change));
	}
});
