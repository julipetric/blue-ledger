import { test } from 'node:test';
import assert from 'node:assert/strict';
import { passwordProblem, MIN_LENGTH } from '../src/lib/password.js';

const EMAIL = 'ana.perez@example.com';

test('fewer than 12 characters is refused', () => {
	assert.equal(MIN_LENGTH, 12);
	assert.match(passwordProblem('Abcdefgh1!x', EMAIL), /at least 12/);
	assert.match(passwordProblem('', EMAIL), /at least 12/);
	assert.equal(passwordProblem('Abcdefgh1!xy', EMAIL), null);
});

test('the email address, or its local part, is refused', () => {
	assert.match(passwordProblem('ana.perez@example.com', EMAIL), /email/);
	assert.match(passwordProblem('ANA.PEREZ@EXAMPLE.COM', EMAIL), /email/);
	assert.match(passwordProblem('anaperez', 'anaperez@example.com'), /at least 12/);
	assert.match(passwordProblem('anaperezanap', 'anaperezanap@example.com'), /email/);
});

test('a single character class is refused below 16 characters and accepted from 16', () => {
	assert.match(passwordProblem('qazwsxedcrfv', EMAIL), /Mix letters/);
	assert.match(passwordProblem('384920571634', EMAIL), /Mix letters/);
	assert.equal(passwordProblem('qazwsxedcrfvtgby', EMAIL), null);
	assert.equal(passwordProblem('qazwsxedcrf1', EMAIL), null);
});

test('very common passwords are refused whatever their spacing or case', () => {
	assert.match(passwordProblem('Password123456', EMAIL), /common/);
	assert.match(passwordProblem('pass-word-123456', EMAIL), /common/);
	assert.match(passwordProblem('1234567890123', EMAIL), /common/);
});

test('repetitive passwords are refused', () => {
	assert.match(passwordProblem('aaaaaaaaaaaaaaaaaaaa', EMAIL), /repetitive/);
	assert.match(passwordProblem('abababababab', EMAIL), /repetitive/);
});

test('a long phrase passes', () => {
	assert.equal(passwordProblem('correct horse battery staple', EMAIL), null);
});
