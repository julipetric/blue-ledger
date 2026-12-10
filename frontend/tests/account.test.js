import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';

// `.svelte.js` modules use the `$state` rune, which only the Svelte compiler defines.
globalThis.$state = (value) => value;

const {
	ACCOUNTS_UNAVAILABLE,
	ApiError,
	DAILY_LIMIT,
	DELETION_UNAVAILABLE,
	NOT_CONFIGURED,
	SECOND_FACTOR,
	SERVER_UNREACHABLE,
	TOO_MANY_REQUESTS,
	TRY_AGAIN,
	createTransport,
	requestJson
} = await import('../src/lib/transport.js');
const accountModule = await import('../src/lib/account.svelte.js');
const { account, configureAccount, clearAccount, refresh } = accountModule;

const json = (status, body) =>
	new Response(body === undefined ? null : JSON.stringify(body), {
		status,
		headers: { 'Content-Type': 'application/json' }
	});

const ME = {
	user: { id: 'u1', email: 'ana@example.com', sandbox: false },
	book: { version: 3, kind: 'demo' },
	preferences: { assistant_enabled: false, retention: 'none' }
};

/** An account whose server is `handler(path, init)` and whose tokens are `tokens` in turn. */
function connect(handler, { tokens = ['tok-1', 'tok-2'], signOut = async () => {} } = {}) {
	const calls = [];
	let issued = 0;
	const transport = createTransport({
		fetch: async (path, init) => {
			const headers = new Headers(init.headers);
			calls.push({ path, method: init.method, auth: headers.get('Authorization'), body: init.body });
			return handler(path, init);
		},
		token: async (refreshed) => tokens[Math.min(refreshed ? ++issued : issued, tokens.length - 1)]
	});
	const events = { signOut: [], anonymous: 0 };
	configureAccount({
		json: transport.json,
		signOut: async (scope) => {
			events.signOut.push(scope);
			return signOut(scope);
		},
		signInAnonymously: async () => {
			events.anonymous += 1;
		}
	});
	return { calls, events };
}

beforeEach(() => clearAccount());

test('account.views uses the bearer token', async () => {
	const { calls } = connect(() => json(200, { dashboard: {} }));
	assert.deepEqual(await accountModule.views(), { dashboard: {} });
	assert.equal(calls.length, 1);
	assert.equal(calls[0].path, '/api/me/views');
	assert.equal(calls[0].auth, 'Bearer tok-1');
});

test('a 401 is retried once with a refreshed token', async () => {
	const { calls } = connect((path, init) => (new Headers(init.headers).get('Authorization') === 'Bearer tok-1' ? json(401, { detail: 'the token has expired' }) : json(200, {})));
	await accountModule.views();
	assert.deepEqual(
		calls.map((c) => c.auth),
		['Bearer tok-1', 'Bearer tok-2']
	);
});

test('the request for the authenticator code is not retried and is reported', async () => {
	let asked = 0;
	const calls = [];
	const transport = createTransport({
		fetch: async (path, init) => {
			calls.push(path);
			return json(401, { detail: SECOND_FACTOR });
		},
		token: async () => 'tok',
		onSecondFactor: () => asked++,
		onExpired: () => assert.fail('the session did not expire')
	});
	configureAccount({ json: transport.json, signOut: async () => {}, signInAnonymously: async () => {} });
	await assert.rejects(accountModule.views(), (e) => e instanceof ApiError && e.status === 401 && e.code === 'second-factor');
	assert.equal(calls.length, 1);
	assert.equal(asked, 1);
});

test('a refused refreshed token marks the session as expired', async () => {
	let expired = 0;
	const transport = createTransport({
		fetch: async () => json(401, { detail: 'invalid token' }),
		token: async () => 'tok',
		onExpired: () => expired++
	});
	configureAccount({ json: transport.json, signOut: async () => {}, signInAnonymously: async () => {} });
	await assert.rejects(accountModule.views(), (e) => e.status === 401);
	assert.equal(expired, 1);
});

test('refresh reads the account, and a failed read leaves the state alone', async () => {
	let answer = json(200, ME);
	connect(() => answer);
	await refresh();
	assert.equal(account.ready, true);
	assert.deepEqual(account.user, ME.user);
	assert.deepEqual(account.book, ME.book);
	answer = json(500, { detail: 'x' });
	await assert.rejects(refresh(), (e) => e instanceof ApiError && e.message === SERVER_UNREACHABLE);
	assert.deepEqual(account.book, ME.book);
});

test('refresh keeps a missing book as null and rejects an answer of the wrong shape', async () => {
	connect(() => json(200, { ...ME, book: null }));
	await refresh();
	assert.equal(account.book, null);
	connect(() => json(200, { book: null }));
	await assert.rejects(refresh(), ApiError);
});

test('a 503 on the account read turns the signed-in routes off', async () => {
	connect(() => json(503, { detail: 'the database is unavailable' }));
	await assert.rejects(refresh(), (e) => e.status === 503 && e.message === ACCOUNTS_UNAVAILABLE);
	assert.equal(account.unavailable, true);
});

test('the answer that accounts are not configured turns the signed-in routes off wherever it comes', async () => {
	connect(() => json(503, { detail: NOT_CONFIGURED }));
	await assert.rejects(accountModule.views(), (e) => e.status === 503 && e.message === ACCOUNTS_UNAVAILABLE);
	assert.equal(account.unavailable, true);
});

test('any other 503 is the error of its own request and leaves the signed-in routes on', async () => {
	connect((path) => (path === '/api/me' ? json(200, ME) : json(503, { detail: 'the database is unavailable' })));
	await refresh();
	for (const attempt of [
		() => accountModule.views(),
		() => accountModule.saveSettings({}),
		() => accountModule.savePreferences({ retention: 'none' }),
		() => accountModule.exportAll()
	]) {
		await assert.rejects(attempt(), (e) => e.status === 503 && e.message === TRY_AGAIN);
	}
	assert.equal(account.unavailable, false);
	assert.equal(account.user.id, 'u1');
});

test('forgetting the account tells whoever derived state from it', () => {
	let told = 0;
	const stop = accountModule.onAccountCleared(() => told++);
	clearAccount();
	assert.equal(told, 1);
	stop();
	clearAccount();
	assert.equal(told, 1);
});

test('transactions put the page, the cursor and the account filter in the query', async () => {
	const { calls } = connect(() => json(200, { items: [], next: null }));
	await accountModule.transactions({ limit: 20, before: 7, account: 'Assets:Broker:Alpha' });
	assert.equal(calls[0].path, '/api/me/transactions?limit=20&before=7&account=Assets%3ABroker%3AAlpha');
	await accountModule.transactions();
	assert.equal(calls[1].path, '/api/me/transactions?limit=50');
});

test('checkDraft posts the draft and returns the summary', async () => {
	const summary = { kind: 'buy', title: 'Buy 10 WRLD', lines: ['Cost 1,070.80 USD'] };
	const { calls } = connect(() => json(200, { errors: [], entry: 'e', summary }));
	const checked = await accountModule.checkDraft('draft text');
	assert.deepEqual(checked.summary, summary);
	assert.equal(calls[0].method, 'POST');
	assert.deepEqual(JSON.parse(calls[0].body), { draft: 'draft text' });
});

test('recordDraft sends the book version it was read at and moves to the new one', async () => {
	const { calls } = connect((path) => (path === '/api/me' ? json(200, ME) : json(201, { version: 4 })));
	await refresh();
	await accountModule.recordDraft('entry');
	assert.deepEqual(JSON.parse(calls[1].body), { draft: 'entry', base_version: 3 });
	assert.equal(account.book.version, 4);
});

test('a 409 from recordDraft surfaces the conflict message', async () => {
	connect((path) => (path === '/api/me' ? json(200, ME) : json(409, { detail: 'the book changed since base_version: read it again' })));
	await refresh();
	await assert.rejects(accountModule.recordDraft('entry'), (e) => {
		assert.ok(e instanceof ApiError);
		assert.equal(e.status, 409);
		assert.equal(e.message, 'The portfolio changed since this entry was prepared. Check it again.');
		return true;
	});
	assert.equal(account.book.version, 3);
});

test('a refused draft carries the engine messages', async () => {
	connect((path) => (path === '/api/me' ? json(200, ME) : json(422, { detail: ['line 2: account is not open'] })));
	await refresh();
	await assert.rejects(accountModule.recordDraft('entry'), (e) => e.status === 422 && e.messages[0] === 'line 2: account is not open');
});

test('recordDraft without a book fails before any request', async () => {
	const { calls } = connect(() => json(200, {}));
	await assert.rejects(accountModule.recordDraft('entry'), (e) => e.status === 404);
	assert.equal(calls.length, 0);
});

test('saveSettings and savePreferences send their documents', async () => {
	const { calls } = connect((path) => (path === '/api/me/preferences' ? json(200, { assistant_enabled: true }) : json(200, { settings: { a: 1 }, choices: {} })));
	await accountModule.saveSettings({ a: 1 });
	assert.equal(calls[0].method, 'PUT');
	assert.deepEqual(JSON.parse(calls[0].body), { a: 1 });
	await accountModule.savePreferences({ assistant_enabled: true, consent_version: 1 });
	assert.deepEqual(JSON.parse(calls[1].body), { assistant_enabled: true, consent_version: 1 });
	assert.deepEqual(account.preferences, { assistant_enabled: true });
});

test('activity pages by the id of the oldest item shown', async () => {
	const { calls } = connect(() => json(200, { items: [], next: null }));
	await accountModule.activity();
	await accountModule.activity(41);
	assert.deepEqual(
		calls.map((c) => c.path),
		['/api/me/activity', '/api/me/activity?before=41']
	);
});

test('deleteAccount sends the confirmation and clears state', async () => {
	const { calls, events } = connect((path, init) => (path === '/api/me' && init.method === 'DELETE' ? json(204) : json(200, ME)));
	await refresh();
	assert.equal(account.ready, true);
	await accountModule.deleteAccount();
	const sent = calls.find((c) => c.method === 'DELETE');
	assert.equal(sent.path, '/api/me');
	assert.deepEqual(JSON.parse(sent.body), { confirm: 'DELETE' });
	assert.deepEqual(events.signOut, ['local']);
	assert.equal(account.ready, false);
	assert.equal(account.user, null);
	assert.equal(account.book, null);
});

test('deleteAccount keeps the session and the state when the server refuses, and may be retried', async () => {
	let refusing = true;
	const { events } = connect((path, init) =>
		init.method === 'DELETE' ? (refusing ? json(503, { detail: 'the data is deleted but the sign-in could not be removed: repeat the request' }) : json(204)) : json(200, ME)
	);
	await refresh();
	await assert.rejects(accountModule.deleteAccount(), (e) => e.status === 503 && e.message === accountModule.DELETION_INCOMPLETE);
	assert.deepEqual(events.signOut, []);
	assert.equal(account.user.id, 'u1');
	assert.equal(account.unavailable, false);
	refusing = false;
	await accountModule.deleteAccount();
	assert.deepEqual(events.signOut, ['local']);
	assert.equal(account.user, null);
});

test('deleteAccount reports a server without account deletion as a plain error, not as an unfinished deletion', async () => {
	const { events } = connect((path, init) =>
		init.method === 'DELETE' ? json(503, { detail: 'account deletion is not configured on this server' }) : json(200, ME)
	);
	await refresh();
	await assert.rejects(
		accountModule.deleteAccount(),
		(e) =>
			e.status === 503 &&
			e.message === DELETION_UNAVAILABLE &&
			e.message !== accountModule.DELETION_INCOMPLETE &&
			!/try again/i.test(e.message)
	);
	assert.deepEqual(events.signOut, []);
	assert.equal(account.user.id, 'u1');
	assert.equal(account.unavailable, false);
});

test('signOutEverywhere ends every session and clears state', async () => {
	const { events } = connect(() => json(200, ME));
	await refresh();
	await accountModule.signOutEverywhere();
	assert.deepEqual(events.signOut, ['global']);
	assert.equal(account.user, null);
	assert.equal(account.ready, false);
});

test('startSandbox signs in anonymously and reads the account', async () => {
	const { events } = connect(() => json(200, { ...ME, user: { ...ME.user, sandbox: true } }));
	await accountModule.startSandbox();
	assert.equal(events.anonymous, 1);
	assert.equal(account.user.sandbox, true);
});

test('a sign-in that triggers the auth-change read still costs one GET /api/me', async () => {
	const reads = [];
	const transport = createTransport({
		fetch: async (path, init) => {
			reads.push(`${init.method ?? 'GET'} ${path}`);
			await new Promise((resolve) => setTimeout(resolve, 5));
			return json(200, { ...ME, user: { ...ME.user, sandbox: true } });
		},
		token: async () => 'tok'
	});
	let stray;
	configureAccount({
		json: transport.json,
		signOut: async () => {},
		// The session-change handler schedules its own read right after the sign-in.
		signInAnonymously: async () => {
			stray = new Promise((resolve) => setTimeout(resolve, 0)).then(() => accountModule.ensureLoaded().catch(() => {}));
		}
	});
	await accountModule.startSandbox();
	await stray;
	assert.deepEqual(reads, ['GET /api/me']);
	assert.equal(account.ready, true);
});

test('a session-change read that arrives after the account is loaded does not read again', async () => {
	const { calls } = connect(() => json(200, ME));
	await accountModule.startSandbox();
	await accountModule.ensureLoaded();
	assert.equal(calls.filter((c) => c.path === '/api/me').length, 1);
});

test('a refused sandbox read is made once even when the session-change read joins it', async () => {
	const reads = [];
	const transport = createTransport({
		fetch: async (path) => {
			reads.push(path);
			await new Promise((resolve) => setTimeout(resolve, 5));
			return json(429, { detail: 'too many sandboxes from this address' });
		},
		token: async () => 'tok'
	});
	let stray;
	configureAccount({
		json: transport.json,
		signOut: async () => {},
		signInAnonymously: async () => {
			stray = new Promise((resolve) => setTimeout(resolve, 0)).then(() => accountModule.ensureLoaded().catch((e) => e));
		}
	});
	await assert.rejects(accountModule.startSandbox(), (e) => e.status === 429);
	assert.equal((await stray).status, 429);
	assert.deepEqual(reads, ['/api/me']);
});

test('deleteAccount ends in the signed-out state when only the local sign-out fails', async () => {
	const { events } = connect((path, init) => (init.method === 'DELETE' ? json(204) : json(200, ME)), {
		signOut: async () => {
			throw new Error('the sign-in service is not reachable');
		}
	});
	await refresh();
	await accountModule.deleteAccount();
	assert.deepEqual(events.signOut, ['local']);
	assert.equal(account.ready, false);
	assert.equal(account.user, null);
});

test('a sandbox the server refuses leaves no session behind', async () => {
	const { events } = connect(() => json(429, { detail: 'too many sandboxes from this address' }));
	await assert.rejects(accountModule.startSandbox(), (e) => e.status === 429 && /tomorrow/.test(e.message));
	assert.deepEqual(events.signOut, ['local']);
	assert.equal(account.user, null);
});

test('createBook posts the kind and reads the account again', async () => {
	let created = false;
	const { calls } = connect((path, init) => {
		if (init.method === 'POST') {
			created = true;
			return json(201, { version: 1, kind: 'empty' });
		}
		return json(200, { ...ME, book: created ? { version: 1, kind: 'empty' } : null });
	});
	await accountModule.createBook('empty');
	assert.deepEqual(JSON.parse(calls[0].body), { kind: 'empty' });
	assert.deepEqual(account.book, { version: 1, kind: 'empty' });
});

// The request layer.

async function rejection(status, body) {
	try {
		await requestJson(async () => json(status, body));
	} catch (e) {
		assert.ok(e instanceof ApiError);
		return e;
	}
	assert.fail('the request should have thrown');
}

test('a network error throws and may be retried', async () => {
	await assert.rejects(
		requestJson(async () => {
			throw new TypeError('Failed to fetch');
		}),
		(e) => e.status === 0 && e.message === SERVER_UNREACHABLE
	);
});

test('500 and 502 throw with the retry message', async () => {
	for (const status of [500, 502]) assert.equal((await rejection(status, { detail: 'x' })).message, SERVER_UNREACHABLE);
});

test('a 429 says how long to wait by its Retry-After', async () => {
	const limited = async (retryAfter) => {
		const headers = { 'Content-Type': 'application/json', ...(retryAfter === null ? {} : { 'Retry-After': retryAfter }) };
		try {
			await requestJson(async () => new Response('{}', { status: 429, headers }));
		} catch (e) {
			return e.message;
		}
	};
	assert.equal(await limited('1'), TOO_MANY_REQUESTS);
	assert.equal(await limited('60'), TOO_MANY_REQUESTS);
	assert.equal(await limited('120'), TOO_MANY_REQUESTS);
	assert.equal(await limited('121'), DAILY_LIMIT);
	assert.equal(await limited('43200'), DAILY_LIMIT);
	assert.equal(await limited('soon'), DAILY_LIMIT);
	assert.equal(await limited(null), DAILY_LIMIT);
	assert.equal(TOO_MANY_REQUESTS, 'Too many requests. Try again in a minute.');
});

test('401, 404 and 409 keep their status', async () => {
	for (const status of [401, 404, 409]) assert.equal((await rejection(status, { detail: 'no' })).status, status);
});

test('a 422 carries the server messages and never the raw body', async () => {
	assert.deepEqual((await rejection(422, { detail: ['a', { msg: 'b' }] })).messages, ['a', 'b']);
	assert.deepEqual((await rejection(422, null)).messages, ['The request was rejected.']);
});

test('only the 503 that says accounts are not configured raises the unavailable hook', async () => {
	let called = 0;
	const hooks = { onUnavailable: () => called++ };
	await assert.rejects(requestJson(async () => json(503, { detail: NOT_CONFIGURED }), {}, hooks), ApiError);
	assert.equal(called, 1);
	await assert.rejects(requestJson(async () => json(503, { detail: 'the database is unavailable' }), {}, hooks), ApiError);
	await assert.rejects(requestJson(async () => json(503, {}), {}, hooks), ApiError);
	assert.equal(called, 1);
});
