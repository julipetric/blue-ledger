import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createSession } from '../src/lib/agent/session.js';

const READY = { key: 'demo', ready: true, own: false, enabled: true };

function deferred() {
	let resolve, reject;
	const promise = new Promise((res, rej) => ((resolve = res), (reject = rej)));
	return { promise, resolve, reject };
}

/**
 * A session over a plain state object and a scripted conversation. `script(text, hooks, signal,
 * n)` plays one question; `hooks` are the ones the session handed to `start`.
 */
function setup(script, { describeError = (e) => `ERR:${e.message}` } = {}) {
	const state = { items: [], busy: false, pending: null, available: false, reason: 'loading' };
	const log = { started: 0, hooks: [], recorded: [] };
	let n = 0;
	const session = createSession({
		state,
		describeError,
		start(hooks) {
			log.started += 1;
			log.hooks.push(hooks);
			return {
				async ask(text, { signal }) {
					n += 1;
					return script(text, hooks, signal, n, log);
				},
			};
		},
	});
	session.sync(READY);
	return { state, session, log };
}

const kinds = (state) => state.items.map((i) => `${i.kind}:${i.text}`);
const tick = () => new Promise((r) => setImmediate(r));

test('a second question streams into its own reply, below its own user message', async () => {
	const { state, session } = setup(async (text, hooks) => {
		hooks.onText(`a-${text}`);
		hooks.onText('!');
		return { status: 'done' };
	});
	await session.ask('one');
	await session.ask('two');
	assert.deepEqual(kinds(state), ['user:one', 'assistant:a-one!', 'user:two', 'assistant:a-two!']);
});

test('text after a tool call opens a new reply', async () => {
	const { state, session } = setup(async (_t, hooks) => {
		hooks.onText('before');
		hooks.onActivity({ name: 'get_view' });
		hooks.onText('after');
		return { status: 'done' };
	});
	await session.ask('q');
	assert.deepEqual(kinds(state), ['user:q', 'assistant:before', 'activity:Reading a view', 'assistant:after']);
});

test('a question stopped mid-stream ignores text, activity and cards that arrive late', async () => {
	const gate = deferred();
	const { state, session, log } = setup(async (_t, hooks, signal) => {
		hooks.onText('partial');
		await new Promise((resolve) => signal.addEventListener('abort', resolve));
		await gate.promise;
		hooks.onText('LATE');
		hooks.onActivity({ name: 'get_view' });
		assert.equal(await hooks.confirm({ entry: 'E', summary: 'S' }), false);
		throw new DOMException('aborted', 'AbortError');
	});
	const done = session.ask('q');
	await tick();
	session.stop();
	gate.resolve();
	await done;
	assert.deepEqual(kinds(state), ['user:q', 'assistant:partial', 'note:Stopped.']);
	assert.equal(state.pending, null);
	assert.equal(state.busy, false);
	assert.equal(log.started, 1);
});

test('after a stop the conversation is reused and the next question starts a new reply', async () => {
	const { state, session, log } = setup(async (text, hooks, signal) => {
		hooks.onText(`first-${text}`);
		if (text === 'one') {
			await new Promise((resolve) => signal.addEventListener('abort', resolve));
			throw new DOMException('aborted', 'AbortError');
		}
		return { status: 'done' };
	});
	const done = session.ask('one');
	await tick();
	session.stop();
	await done;
	await session.ask('two');
	assert.deepEqual(kinds(state), ['user:one', 'assistant:first-one', 'note:Stopped.', 'user:two', 'assistant:first-two']);
	assert.equal(log.started, 1);
});

test('reset with a card open answers the card no, records nothing and clears the transcript', async () => {
	const { state, session, log } = setup(async (_t, hooks) => {
		const answer = await hooks.confirm({ entry: 'E', summary: 'S' });
		if (answer === true) hooks.onRecorded('E');
		throw new DOMException('aborted', 'AbortError');
	});
	const done = session.ask('q');
	await tick();
	assert.deepEqual(state.pending, { entry: 'E', summary: 'S' });
	session.reset();
	await done;
	assert.equal(state.pending, null);
	assert.deepEqual(state.items, []);
	assert.equal(state.busy, false);
	assert.deepEqual(log.recorded, []);
});

test('a result that arrives after a reset changes nothing', async () => {
	const gate = deferred();
	const { state, session } = setup(async (_t, hooks) => {
		await gate.promise;
		hooks.onText('LATE');
		hooks.onActivity({ name: 'get_view' });
		hooks.onRecorded('E');
		return { status: 'refused' };
	});
	const done = session.ask('q');
	await tick();
	session.reset();
	gate.resolve();
	await done;
	assert.deepEqual(state.items, []);
	assert.equal(state.busy, false);
});

test('a failure after a reset is not shown', async () => {
	const gate = deferred();
	const { state, session } = setup(async () => {
		await gate.promise;
		throw new Error('boom');
	});
	const done = session.ask('q');
	await tick();
	session.reset();
	gate.resolve();
	await done;
	assert.deepEqual(state.items, []);
});

test('answering the card twice is harmless', async () => {
	const answers = [];
	const { state, session } = setup(async (_t, hooks) => {
		answers.push(await hooks.confirm({ entry: 'E', summary: 'S' }));
		return { status: 'done' };
	});
	const done = session.ask('q');
	await tick();
	session.decide(true);
	session.decide(false);
	session.decide(true);
	await done;
	assert.deepEqual(answers, [true]);
	assert.ok(!kinds(state).some((k) => k.startsWith('note:Entry discarded')));
	assert.equal(state.pending, null);
});

test('discarding the card resolves it no and says so', async () => {
	const answers = [];
	const { state, session } = setup(async (_t, hooks) => {
		answers.push(await hooks.confirm({ entry: 'E', summary: 'S' }));
		return { status: 'done' };
	});
	const done = session.ask('q');
	await tick();
	session.decide(false);
	await done;
	assert.deepEqual(answers, [false]);
	assert.deepEqual(kinds(state), ['user:q', 'note:Entry discarded.']);
});

test('a change of identity drops the conversation', async () => {
	const { state, session, log } = setup(async (_t, hooks) => {
		hooks.onText('hi');
		return { status: 'done' };
	});
	await session.ask('one');
	assert.equal(log.started, 1);
	session.sync({ ...READY, key: 'guest::' });
	assert.deepEqual(state.items, []);
	// The new identity is the demo again: the next question starts a fresh conversation.
	session.sync(READY);
	await session.ask('two');
	assert.equal(log.started, 2);
	assert.deepEqual(kinds(state), ['user:two', 'assistant:hi']);
});

test('the same identity keeps the conversation', async () => {
	const { state, session, log } = setup(async () => ({ status: 'done' }));
	await session.ask('one');
	session.sync(READY);
	await session.ask('two');
	assert.equal(log.started, 1);
	assert.equal(state.items.length, 2);
});

test('availability follows loading, own books and the site configuration', async () => {
	const { state, session } = setup(async () => ({ status: 'done' }));
	session.sync({ ...READY, ready: false });
	assert.deepEqual([state.available, state.reason], [false, 'loading']);
	session.sync({ ...READY, own: true });
	assert.deepEqual([state.available, state.reason], [false, 'own-book']);
	session.sync({ ...READY, enabled: false });
	assert.deepEqual([state.available, state.reason], [false, 'disabled']);
	session.sync(READY);
	assert.deepEqual([state.available, state.reason], [true, null]);
});

test('questions are refused while unavailable, busy or waiting on a card', async () => {
	const gate = deferred();
	const { state, session, log } = setup(async (_t, hooks) => {
		await gate.promise;
		await hooks.confirm({ entry: 'E', summary: 'S' });
		return { status: 'done' };
	});
	session.sync({ ...READY, own: true });
	await session.ask('nope');
	assert.equal(log.started, 0);
	session.sync(READY);
	const done = session.ask('one');
	await session.ask('while busy');
	gate.resolve();
	await tick();
	await session.ask('while card');
	session.decide(false);
	await done;
	assert.deepEqual(kinds(state).filter((k) => k.startsWith('user:')), ['user:one']);
});

test('errors become a person-facing line, and the conversation stays usable', async () => {
	let first = true;
	const { state, session } = setup(async () => {
		if (first) {
			first = false;
			throw Object.assign(new Error('x'), { status: 429 });
		}
		return { status: 'done' };
	}, { describeError: () => 'LINE' });
	await session.ask('one');
	assert.deepEqual(kinds(state), ['user:one', 'error:LINE']);
	assert.equal(state.busy, false);
	await session.ask('two');
	assert.equal(state.busy, false);
	assert.equal(state.items.at(-1).kind, 'user');
});

test('entries recorded by a question that then fails are called out', async () => {
	const { state, session } = setup(async (_t, hooks) => {
		hooks.onRecorded('E');
		throw new Error('boom');
	});
	await session.ask('q');
	assert.deepEqual(kinds(state), [
		'user:q',
		'recorded:E',
		'error:ERR:boom',
		'note:Entries recorded during that question stay in this chat’s copy of the book.',
	]);
});

test('outcomes that end a question early are explained', async () => {
	const { state, session } = setup(async () => ({ status: 'limit' }));
	await session.ask('q');
	assert.match(state.items.at(-1).text, /step limit/);
});
