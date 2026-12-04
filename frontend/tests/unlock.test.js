import { test } from 'node:test';
import assert from 'node:assert/strict';
import { decideUnlock, planUnlock } from '../src/lib/unlock.js';
import { keyAad, newUserKey, wrapUserKey } from '../src/lib/crypto.js';

const wrapper = () =>
	crypto.subtle.generateKey({ name: 'AES-GCM', length: 256 }, false, ['encrypt', 'decrypt']);

test('decideUnlock covers every combination', () => {
	const none = { wrapped_key: 'c', previous_wrapped_key: null };
	const some = { wrapped_key: 'c', previous_wrapped_key: 'p' };
	const missing = { wrapped_key: 'c' };
	assert.equal(decideUnlock(none, { current: true, previous: false }), 'open');
	assert.equal(decideUnlock(missing, { current: true, previous: false }), 'open');
	assert.equal(decideUnlock(some, { current: true, previous: false }), 'open-and-clear');
	assert.equal(decideUnlock(some, { current: true, previous: true }), 'open-and-clear');
	assert.equal(decideUnlock(some, { current: false, previous: true }), 'restore-previous');
	assert.equal(decideUnlock(some, { current: false, previous: false }), 'wrong-password');
	assert.equal(decideUnlock(none, { current: false, previous: false }), 'wrong-password');
	// A previous key that "opens" is meaningless when none is stored.
	assert.equal(decideUnlock(none, { current: false, previous: true }), 'wrong-password');
	assert.equal(decideUnlock({ wrapped_key: 'c', previous_wrapped_key: '' }, { current: false, previous: true }), 'wrong-password');
});

test('planUnlock opens the key with the password that matches each stored wrapped key', async () => {
	const aad = keyAad('user-1');
	const userKey = await newUserKey();
	const oldWrap = await wrapper();
	const newWrap = await wrapper();
	const other = await wrapper();
	const wrappedOld = await wrapUserKey(userKey, oldWrap, aad);
	const wrappedNew = await wrapUserKey(userKey, newWrap, aad);
	const raw = async (k) => Buffer.from(await crypto.subtle.exportKey('raw', k)).toString('hex');
	const expected = await raw(userKey);

	// Settled: only the current wrapped key.
	const settled = { wrapped_key: wrappedNew, previous_wrapped_key: null };
	let plan = await planUnlock(settled, newWrap, aad);
	assert.equal(plan.action, 'open');
	assert.equal(await raw(plan.key), expected);
	assert.equal((await planUnlock(settled, oldWrap, aad)).action, 'wrong-password');

	// Change in flight or half done: both wrapped keys are stored.
	const flight = { wrapped_key: wrappedNew, previous_wrapped_key: wrappedOld };
	plan = await planUnlock(flight, newWrap, aad);
	assert.equal(plan.action, 'open-and-clear');
	assert.equal(await raw(plan.key), expected);
	plan = await planUnlock(flight, oldWrap, aad);
	assert.equal(plan.action, 'restore-previous');
	assert.equal(await raw(plan.key), expected);
	plan = await planUnlock(flight, other, aad);
	assert.equal(plan.action, 'wrong-password');
	assert.equal(plan.key, null);

	// Another user's id never opens it.
	assert.equal((await planUnlock(flight, newWrap, keyAad('user-2'))).action, 'wrong-password');
});
