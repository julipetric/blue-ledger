import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildParams, describeError, sender } from '../src/lib/agent/request.js';
import { demoBook, openBook } from '../src/lib/agent/books.js';

const base = { system: 'SYSTEM', tools: [{ name: 't' }], messages: [{ role: 'user', content: 'hi' }] };

test('buildParams adds fallbacks for opus and sonnet only', () => {
	for (const model of ['claude-opus-5-5', 'claude-sonnet-5-5']) {
		const params = buildParams({ model, ...base });
		assert.deepEqual(params.betas, ['server-side-fallback-2026-07-01']);
		assert.equal(params.fallbacks, 'default');
	}
	const haiku = buildParams({ model: 'claude-haiku-5-5', ...base });
	assert.ok(!('betas' in haiku));
	assert.ok(!('fallbacks' in haiku));
});

test('buildParams sends no thinking, tool_choice or sampling fields', () => {
	for (const model of ['claude-opus-5-5', 'claude-sonnet-5-5', 'claude-haiku-5-5']) {
		const params = buildParams({ model, ...base });
		for (const key of ['thinking', 'tool_choice', 'temperature', 'top_p', 'top_k']) {
			assert.ok(!(key in params), `${key} must not be sent`);
		}
		assert.equal(params.max_tokens, 8000);
		assert.deepEqual(params.output_config, { effort: 'medium' });
		assert.equal(params.model, model);
		assert.equal(params.system, 'SYSTEM');
		assert.deepEqual(params.tools, base.tools);
		assert.deepEqual(params.messages, base.messages);
	}
});

test('buildParams leaves system and tools out of the body when they are undefined', () => {
	const params = buildParams({ model: 'claude-opus-5-5', system: undefined, tools: undefined, messages: base.messages });
	assert.ok(!('system' in params));
	assert.ok(!('tools' in params));
	assert.deepEqual(params.messages, base.messages);
});

test('sender streams text and resolves content and stop_reason of the final message', async () => {
	const seen = {};
	const listeners = {};
	const client = {
		beta: {
			messages: {
				stream(params, options) {
					seen.params = params;
					seen.options = options;
					const stream = {
						on(event, fn) {
							listeners[event] = fn;
							return stream;
						},
						async finalMessage() {
							listeners.text?.('Hel', 'Hel');
							listeners.text?.('lo', 'Hello');
							return { content: [{ type: 'text', text: 'Hello' }], stop_reason: 'end_turn', usage: {} };
						},
					};
					return stream;
				},
			},
		},
	};
	const send = sender(client, { model: 'claude-opus-5-5', system: 'S', tools: [] });
	const controller = new AbortController();
	const chunks = [];
	const out = await send([{ role: 'user', content: 'hi' }], { signal: controller.signal, onText: (t) => chunks.push(t) });
	assert.deepEqual(out, { content: [{ type: 'text', text: 'Hello' }], stop_reason: 'end_turn' });
	assert.deepEqual(chunks, ['Hel', 'lo']);
	assert.equal(seen.options.signal, controller.signal);
	assert.deepEqual(seen.params.messages, [{ role: 'user', content: 'hi' }]);
	assert.equal(seen.params.model, 'claude-opus-5-5');
});

test('sender drops text deltas that arrive after the abort', async () => {
	const listeners = {};
	const client = {
		beta: {
			messages: {
				stream() {
					const stream = {
						on(event, fn) {
							listeners[event] = fn;
							return stream;
						},
						async finalMessage() {
							listeners.text('before');
							controller.abort();
							listeners.text('after');
							return { content: [], stop_reason: 'end_turn' };
						},
					};
					return stream;
				},
			},
		},
	};
	const controller = new AbortController();
	const chunks = [];
	await sender(client, { model: 'claude-opus-5-5' })([], { signal: controller.signal, onText: (t) => chunks.push(t) });
	assert.deepEqual(chunks, ['before']);
});

test('describeError names the demo limit for 429 and never exposes raw bodies', () => {
	assert.equal(describeError({ status: 429, message: '429 {"type":"error"}' }), 'The demo assistant reached its limit. Try again later.');
	const other = describeError({ status: 500, message: '500 {"type":"error","error":{"message":"x"}}' });
	assert.ok(!other.includes('{'));
	assert.ok(other.length > 0);
	assert.ok(describeError(new TypeError('Failed to fetch')).toLowerCase().includes('reach'));
	assert.ok(describeError(undefined).length > 0);
	assert.ok(!/sk-ant/.test(describeError({ status: 401, message: 'invalid x-api-key sk-ant-abc' })));
});

function fakeCall(log) {
	let seed = 0;
	return async (name, args) => {
		log.push([name, structuredClone(args)]);
		if (name === 'seed') return `SEED${++seed}`;
		if (name === 'append') return args.journal + '\n' + args.draft;
		if (name === 'preview') return { errors: [], entry: `BOOKED(${args.draft})` };
		if (name === 'views') return { allocation: { rows: [1] }, snapshot: { summary: { v: 1 }, lens_totals: {} } };
		return { name };
	};
}

test('demoBook keeps entries to itself', async () => {
	const log = [];
	const call = fakeCall(log);
	const a = demoBook(call, null);
	await a.context();
	assert.deepEqual(log[0], ['seed', { kind: 'demo' }]);
	assert.deepEqual(log[1], ['context', { journal: 'SEED1' }]);

	await a.record('E1');
	await a.query('SELECT 1');
	const last = log.at(-1);
	assert.equal(last[0], 'query');
	assert.equal(last[1].journal, 'SEED1\nE1');
	await a.transactions({ account: null, before: null, limit: 5 });
	assert.deepEqual(log.at(-1), ['transactions', { journal: 'SEED1\nE1', account: null, before: null, limit: 5 }]);
	await a.preview('D');
	assert.deepEqual(log.at(-1), ['preview', { journal: 'SEED1\nE1', draft: 'D' }]);

	const b = demoBook(call, null);
	await b.context();
	assert.equal(log.filter(([n]) => n === 'seed').length, 2);
	assert.deepEqual(log.at(-1), ['context', { journal: 'SEED2' }]);
	// The first book did not see the second one's seed, nor the other way round.
	await a.query('SELECT 2');
	assert.equal(log.at(-1)[1].journal, 'SEED1\nE1');
});

test('demoBook seeds once and runs concurrent first calls on the same seed', async () => {
	const log = [];
	const book = demoBook(fakeCall(log), null);
	await Promise.all([book.context(), book.query('SELECT 1'), book.transactions({})]);
	assert.equal(log.filter(([n]) => n === 'seed').length, 1);
});

test('demoBook view picks the named view of the computed views', async () => {
	const log = [];
	const book = demoBook(fakeCall(log), { custom: true });
	assert.deepEqual(await book.view('allocation'), { rows: [1] });
	assert.deepEqual(await book.view('snapshot'), { summary: { v: 1 }, lens_totals: {} });
	const views = log.filter(([n]) => n === 'views');
	assert.deepEqual(views[0][1], { journal: 'SEED1', document: { custom: true } });
	await assert.rejects(book.view('nope'), /nope/);
});

test('demoBook reads the settings document when it is given as a function', async () => {
	const log = [];
	let doc = null;
	const book = demoBook(fakeCall(log), () => doc);
	await book.view('allocation');
	doc = { v: 2 };
	await book.view('allocation');
	const views = log.filter(([n]) => n === 'views');
	assert.equal(views[0][1].document, null);
	assert.deepEqual(views[1][1].document, { v: 2 });
});

test('demoBook surfaces engine rejections as errors that carry the messages', async () => {
	const call = async (name) => {
		if (name === 'seed') return 'S';
		throw Object.assign(new Error('rejected'), { errors: ['bad entry'] });
	};
	const book = demoBook(call, null);
	await assert.rejects(book.preview('x'), (e) => Array.isArray(e.errors) && e.errors[0] === 'bad entry');
});

test('openBook maps the book onto the open portfolio functions', async () => {
	const log = [];
	const api = {
		loadSettings: async () => ({ choices: { accounts: ['A'] } }),
		recompute: async () => ({ drift: { x: 1 } }),
		listTransactions: async (a) => (log.push(['list', a]), { items: [], next: null }),
		recordDraft: async (d) => log.push(['record', d]),
		preview: async (d) => ({ errors: [], entry: d }),
		query: async (q) => ({ q }),
		context: async () => ({ today: 'T' }),
	};
	const book = openBook(api);
	assert.deepEqual(await book.view('drift'), { x: 1 });
	await assert.rejects(book.view('nope'), /nope/);
	await book.transactions({ account: null, before: null, limit: 3 });
	await book.record('E');
	assert.deepEqual(log, [['list', { account: null, before: null, limit: 3 }], ['record', 'E']]);
	assert.deepEqual(await book.query('SELECT 1'), { q: 'SELECT 1' });
	assert.deepEqual(await book.context(), { today: 'T' });
	assert.deepEqual((await book.preview('d')).entry, 'd');
});

test('demoBook tries the seed again after it failed', async () => {
	let attempts = 0;
	const call = async (name) => {
		if (name === 'seed') {
			attempts += 1;
			if (attempts === 1) throw new Error('boot failed');
			return 'S';
		}
		return { ok: true };
	};
	const book = demoBook(call, null);
	await assert.rejects(book.context(), /boot failed/);
	assert.deepEqual(await book.context(), { ok: true });
	assert.equal(attempts, 2);
});
