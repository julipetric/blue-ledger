import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { MAX_RESULT_CHARS, TOOL_NAMES, VIEWS, runTool } from '../src/lib/agent/tools.js';

function fakeBook(overrides = {}) {
	const calls = [];
	const record = (name, result) => async (...args) => {
		calls.push([name, ...args]);
		return typeof result === 'function' ? result(...args) : result;
	};
	const book = {
		calls,
		context: record('context', { today: '2026-01-01' }),
		view: record('view', { rows: [] }),
		transactions: record('transactions', { items: [], next: null }),
		query: record('query', { columns: [], rows: [], truncated: false }),
		preview: record('preview', { errors: [], entry: 'BOOKED' }),
		record: record('record', undefined),
	};
	for (const [k, v] of Object.entries(overrides)) book[k] = record(k, v);
	return book;
}

const propose = { name: 'propose_transaction', input: { draft: 'raw draft', summary: 'Buy 1 X' } };

test('propose records the previewed text only after a yes', async () => {
	const book = fakeBook();
	const cards = [];
	const confirm = async (card) => (cards.push(card), true);
	const out = await runTool(propose, { book, confirm });
	assert.deepEqual(book.calls.filter((c) => c[0] === 'record'), [['record', 'BOOKED']]);
	assert.deepEqual(cards, [{ entry: 'BOOKED', summary: 'Buy 1 X' }]);
	assert.deepEqual(out, { content: '{"status":"recorded","entry":"BOOKED"}', isError: false });
});

test('a no records nothing', async () => {
	const book = fakeBook();
	const out = await runTool(propose, { book, confirm: async () => false });
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
	assert.deepEqual(out, { content: '{"status":"declined"}', isError: false });
});

test('gate errors never reach the card', async () => {
	const book = fakeBook({ preview: { errors: ['bad'], entry: null } });
	let asked = false;
	const out = await runTool(propose, { book, confirm: async () => ((asked = true), true) });
	assert.equal(asked, false);
	assert.equal(out.isError, true);
	assert.match(out.content, /bad/);
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
});

test('a record that fails is reported', async () => {
	const book = fakeBook({
		record: () => {
			throw new Error('Another session changed your portfolio');
		},
	});
	const out = await runTool(propose, { book, confirm: async () => true });
	assert.equal(out.isError, true);
	assert.match(out.content, /Another session changed your portfolio/);
});

test('engine errors list is joined', async () => {
	const book = fakeBook({
		query: () => {
			throw Object.assign(new Error('x'), { errors: ['one', 'two'] });
		},
	});
	const out = await runTool({ name: 'run_query', input: { bql: 'SELECT 1' } }, { book });
	assert.equal(out.isError, true);
	assert.match(out.content, /one; two/);
});

test('invalid input is refused before any call', async () => {
	const book = fakeBook();
	const bad = [
		{ name: 'get_view', input: { view: 'secrets' } },
		{ name: 'get_view', input: { view: 'totals', extra: 1 } },
		{ name: 'run_query', input: {} },
		{ name: 'run_query', input: { bql: '' } },
		{ name: 'run_query', input: { bql: 5 } },
		{ name: 'get_book_context', input: { a: 1 } },
		{ name: 'list_transactions', input: { account: null, before: null } },
		{ name: 'list_transactions', input: { account: null, before: 1.5, limit: 10 } },
		{ name: 'list_transactions', input: { account: 3, before: null, limit: 10 } },
		{ name: 'list_transactions', input: { account: null, before: null, limit: '10' } },
		{ name: 'propose_transaction', input: { draft: '', summary: 's' } },
		{ name: 'propose_transaction', input: { draft: 'd', summary: '' } },
		{ name: 'no_such_tool', input: {} },
		{ name: 'run_query', input: null },
		{ name: 'run_query', input: [] },
	];
	for (const call of bad) {
		const out = await runTool(call, { book, confirm: async () => true });
		assert.equal(out.isError, true, JSON.stringify(call));
	}
	assert.deepEqual(book.calls, []);
});

test('oversized results are cut and say so', async () => {
	const book = fakeBook({ view: 'x'.repeat(100000) });
	const out = await runTool({ name: 'get_view', input: { view: 'allocation' } }, { book });
	assert.ok(out.content.length <= MAX_RESULT_CHARS);
	assert.match(out.content, /truncated/);
	assert.equal(JSON.parse(out.content).truncated, true);
});

test('totals reduces the snapshot view', async () => {
	const book = fakeBook({ view: { summary: { a: 1 }, lens_totals: { USD: 2 }, positions: [1, 2, 3] } });
	const out = await runTool({ name: 'get_view', input: { view: 'totals' } }, { book });
	assert.deepEqual(book.calls, [['view', 'snapshot']]);
	assert.deepEqual(JSON.parse(out.content), { summary: { a: 1 }, lens_totals: { USD: 2 } });
});

test('other views pass through by name', async () => {
	const book = fakeBook();
	await runTool({ name: 'get_view', input: { view: 'drift' } }, { book });
	assert.deepEqual(book.calls, [['view', 'drift']]);
});

test('list_transactions clamps the limit and passes the cursor', async () => {
	const book = fakeBook();
	await runTool({ name: 'list_transactions', input: { account: 'Assets:A', before: 7, limit: 500 } }, { book });
	await runTool({ name: 'list_transactions', input: { account: null, before: null, limit: 0 } }, { book });
	assert.deepEqual(book.calls, [
		['transactions', { limit: 100, before: 7, account: 'Assets:A' }],
		['transactions', { limit: 1, before: null, account: null }],
	]);
});

test('get_book_context and run_query reach the book', async () => {
	const book = fakeBook();
	const ctx = await runTool({ name: 'get_book_context', input: {} }, { book });
	assert.deepEqual(JSON.parse(ctx.content), { today: '2026-01-01' });
	await runTool({ name: 'run_query', input: { bql: 'SELECT 1' } }, { book });
	assert.deepEqual(book.calls, [['context'], ['query', 'SELECT 1']]);
});

test('a session change is rethrown', async () => {
	const book = fakeBook({
		view: () => {
			throw Object.assign(new Error('gone'), { name: 'SessionChanged' });
		},
	});
	await assert.rejects(runTool({ name: 'get_view', input: { view: 'goals' } }, { book }), { name: 'SessionChanged' });
});

test('the tool names and views match agent/tools.json', () => {
	const defs = JSON.parse(readFileSync(new URL('../../agent/tools.json', import.meta.url), 'utf8'));
	assert.deepEqual([...TOOL_NAMES].sort(), defs.map((d) => d.name).sort());
	const view = defs.find((d) => d.name === 'get_view').input_schema.properties.view.enum;
	assert.deepEqual([...VIEWS].sort(), [...view].sort());
});

test('only an explicit true from confirm records', async () => {
	for (const answer of ['yes', {}, 1, 'no', undefined]) {
		const book = fakeBook();
		const out = await runTool(propose, { book, confirm: async () => answer });
		assert.equal(book.calls.some((c) => c[0] === 'record'), false, String(answer));
		assert.equal(out.content, '{"status":"declined"}');
	}
});

test('a previewed entry that is not text never reaches the card or the book', async () => {
	for (const preview of [
		{ errors: [], entry: undefined },
		{ errors: [], entry: null },
		{ errors: [], entry: '' },
		{ errors: [], entry: 5 },
		{ entry: 'X' },
		{ errors: 'bad', entry: 'X' },
		undefined,
	]) {
		const book = fakeBook({ preview });
		let asked = false;
		const out = await runTool(propose, { book, confirm: async () => ((asked = true), true) });
		assert.equal(out.isError, true, JSON.stringify(preview));
		assert.equal(asked, false);
		assert.equal(book.calls.some((c) => c[0] === 'record'), false);
	}
});

test('a confirm that throws records nothing and reports an error', async () => {
	const book = fakeBook();
	const out = await runTool(propose, {
		book,
		confirm: async () => {
			throw new Error('card closed');
		},
	});
	assert.equal(out.isError, true);
	assert.match(out.content, /card closed/);
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
});

test('a missing confirm records nothing and reports an error', async () => {
	const book = fakeBook();
	const out = await runTool(propose, { book });
	assert.equal(out.isError, true);
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
});

test('preview receives the raw draft text', async () => {
	const book = fakeBook();
	await runTool(propose, { book, confirm: async () => false });
	assert.deepEqual(book.calls[0], ['preview', 'raw draft']);
});

test('a recorded outcome survives truncation of a huge entry', async () => {
	const book = fakeBook({ preview: { errors: [], entry: 'E'.repeat(100000) } });
	const out = await runTool(propose, { book, confirm: async () => true });
	assert.ok(out.content.length <= MAX_RESULT_CHARS);
	const parsed = JSON.parse(out.content);
	assert.equal(parsed.status, 'recorded');
	assert.equal(parsed.truncated, true);
});
