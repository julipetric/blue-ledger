import { test } from 'node:test';
import assert from 'node:assert/strict';
import { MAX_STEPS, createConversation } from '../src/lib/agent/loop.js';

function fakeBook(overrides = {}) {
	const calls = [];
	const op = (name, result) => async (...args) => {
		calls.push([name, ...args]);
		return typeof result === 'function' ? result(...args) : result;
	};
	const book = {
		calls,
		context: op('context', { today: '2026-01-01' }),
		view: op('view', { rows: [] }),
		transactions: op('transactions', { items: [], next: null }),
		query: op('query', { columns: [], rows: [], truncated: false }),
		preview: op('preview', { errors: [], entry: 'BOOKED' }),
		record: op('record', undefined),
	};
	for (const [k, v] of Object.entries(overrides)) book[k] = op(k, v);
	return book;
}

/** A `send` that plays `script` in order; each step is a response or a function of the request. */
function scripted(script) {
	const requests = [];
	const send = async (messages, opts) => {
		requests.push({ messages: structuredClone(messages), opts });
		const step = script[requests.length - 1];
		if (step === undefined) throw new Error('The script ran out.');
		return typeof step === 'function' ? step(messages, opts) : step;
	};
	send.requests = requests;
	return send;
}

const text = (t) => ({ type: 'text', text: t });
const toolUse = (id, name = 'get_book_context', input = {}) => ({ type: 'tool_use', id, name, input });
const reply = (content, stop_reason = 'end_turn') => ({ content, stop_reason });
const propose = (id) => toolUse(id, 'propose_transaction', { draft: 'raw', summary: 'Buy 1 X' });

const toolUseIds = (messages) =>
	messages.flatMap((m) => (m.role === 'assistant' ? m.content.filter((b) => b.type === 'tool_use').map((b) => b.id) : []));
const resultIds = (messages) =>
	messages.flatMap((m) => (m.role === 'user' && Array.isArray(m.content) ? m.content.filter((b) => b.type === 'tool_result').map((b) => b.tool_use_id) : []));

test('a tool round trip keeps assistant blocks unchanged', async () => {
	const thinking = { type: 'thinking', thinking: 'hmm', signature: 'sig-abc' };
	const first = [thinking, text('Let me look.'), toolUse('t1')];
	const send = scripted([reply(first, 'tool_use'), reply([text('All set.')])]);
	const activity = [];
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: async () => true, onActivity: (a) => activity.push(a) });
	const out = await chat.ask('How is my book?', {});
	assert.deepEqual(out, { status: 'done' });
	const messages = chat.messages();
	assert.equal(messages.length, 4);
	assert.deepEqual(messages[0], { role: 'user', content: [text('How is my book?')] });
	assert.deepEqual(messages[1].content, first);
	assert.equal(messages[1].role, 'assistant');
	assert.deepEqual(messages[2], {
		role: 'user',
		content: [{ type: 'tool_result', tool_use_id: 't1', content: '{"today":"2026-01-01"}' }],
	});
	assert.deepEqual(messages[3], { role: 'assistant', content: [text('All set.')] });
	assert.deepEqual(activity, [{ name: 'get_book_context', input: {} }]);
	assert.equal(send.requests.length, 2);
	assert.equal(send.requests[1].messages.length, 3);
});

test('send receives the signal and the text callback', async () => {
	const send = scripted([reply([text('hi')])]);
	const onText = () => {};
	const controller = new AbortController();
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true, onText });
	await chat.ask('hello', { signal: controller.signal });
	assert.equal(send.requests[0].opts.signal, controller.signal);
	assert.equal(send.requests[0].opts.onText, onText);
});

test('parallel tool calls answer in one user message', async () => {
	const send = scripted([
		reply([toolUse('a'), toolUse('b', 'get_view', { view: 'holdings' })], 'tool_use'),
		reply([text('done')]),
	]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: async () => true });
	await chat.ask('go', {});
	const messages = chat.messages();
	assert.equal(messages.length, 4);
	assert.deepEqual(
		messages[2].content.map((b) => b.tool_use_id),
		['a', 'b'],
	);
	assert.deepEqual(book.calls.map((c) => c[0]), ['context', 'view']);
});

test('a tool error is flagged with is_error', async () => {
	const send = scripted([reply([toolUse('x', 'nope')], 'tool_use'), reply([text('ok')])]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	await chat.ask('go', {});
	const block = chat.messages()[2].content[0];
	assert.equal(block.is_error, true);
	assert.equal(block.type, 'tool_result');
	assert.match(block.content, /Unknown tool/);
});

test('refusal rolls the question back', async () => {
	const send = scripted([reply([], 'refusal'), reply([text('fine')])]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	const before = chat.messages();
	assert.deepEqual(await chat.ask('q1', {}), { status: 'refused' });
	assert.deepEqual(chat.messages(), before);
	assert.deepEqual(await chat.ask('q2', {}), { status: 'done' });
	assert.deepEqual(chat.messages(), [
		{ role: 'user', content: [text('q2')] },
		{ role: 'assistant', content: [text('fine')] },
	]);
});

test('a refusal after tool rounds removes the whole question but keeps recorded entries', async () => {
	const send = scripted([reply([propose('p1')], 'tool_use'), reply([], 'refusal')]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: async () => true });
	assert.deepEqual(await chat.ask('buy', {}), { status: 'refused' });
	assert.deepEqual(chat.messages(), []);
	assert.deepEqual(book.calls.filter((c) => c[0] === 'record'), [['record', 'BOOKED']]);
});

test('max_tokens with a tool_use runs nothing', async () => {
	const send = scripted([reply([propose('p1')], 'max_tokens'), reply([text('ok')])]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: async () => true });
	const before = chat.messages();
	assert.deepEqual(await chat.ask('buy', {}), { status: 'truncated' });
	assert.deepEqual(chat.messages(), before);
	assert.deepEqual(book.calls, []);
	assert.deepEqual(await chat.ask('again', {}), { status: 'done' });
});

test('max_tokens without a tool_use keeps the partial answer', async () => {
	const send = scripted([reply([text('partial')], 'max_tokens')]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	assert.deepEqual(await chat.ask('q', {}), { status: 'truncated' });
	assert.deepEqual(chat.messages()[1], { role: 'assistant', content: [text('partial')] });
});

test('pause_turn appends the content and asks again', async () => {
	const paused = [{ type: 'server_tool_use', id: 's1', name: 'x', input: {} }];
	const send = scripted([reply(paused, 'pause_turn'), reply([text('done')])]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	assert.deepEqual(await chat.ask('q', {}), { status: 'done' });
	assert.deepEqual(send.requests[1].messages[1], { role: 'assistant', content: paused });
	assert.equal(chat.messages().length, 3);
});

test('an unknown stop reason without a tool_use ends the turn', async () => {
	const send = scripted([reply([text('stopped')], 'stop_sequence')]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	assert.deepEqual(await chat.ask('q', {}), { status: 'done' });
	assert.equal(chat.messages().length, 2);
});

test('a tool_use block under another stop reason runs nothing and leaves a valid history', async () => {
	const send = scripted([reply([toolUse('t1')], 'end_turn')]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: async () => true });
	const out = await chat.ask('q', {});
	assert.equal(out.status, 'truncated');
	assert.deepEqual(chat.messages(), []);
	assert.deepEqual(book.calls, []);
});

test('a send error rolls back and rethrows', async () => {
	const boom = new Error('network down');
	const send = scripted([reply([toolUse('t1')], 'tool_use'), () => Promise.reject(boom)]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	await assert.rejects(chat.ask('q', {}), boom);
	assert.deepEqual(chat.messages(), []);
});

test('stops after eight steps', async () => {
	assert.equal(MAX_STEPS, 8);
	const script = Array.from({ length: 20 }, (_, i) => reply([toolUse(`t${i}`)], 'tool_use'));
	const send = scripted(script);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	assert.deepEqual(await chat.ask('loop', {}), { status: 'limit' });
	assert.equal(send.requests.length, 8);
	const messages = chat.messages();
	assert.deepEqual(resultIds(messages), toolUseIds(messages));
	assert.equal(toolUseIds(messages).length, 8);
	assert.equal(messages.at(-1).role, 'user');
	assert.equal(messages.at(-1).content[0].is_error, true);
	messages.forEach((m, i) => assert.equal(m.role, i % 2 === 0 ? 'user' : 'assistant'));
});

test('after the limit the next question joins the pending user message and rolls back exactly', async () => {
	const script = [
		...Array.from({ length: 8 }, (_, i) => reply([toolUse(`t${i}`)], 'tool_use')),
		() => Promise.reject(new Error('boom')),
		reply([text('continuing')]),
	];
	const send = scripted(script);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	await chat.ask('loop', {});
	const atLimit = chat.messages();
	await assert.rejects(chat.ask('continue', {}), /boom/);
	assert.deepEqual(chat.messages(), atLimit);
	assert.deepEqual(await chat.ask('continue', {}), { status: 'done' });
	const messages = chat.messages();
	assert.equal(messages.length, atLimit.length + 1);
	const merged = messages[atLimit.length - 1];
	assert.equal(merged.role, 'user');
	assert.deepEqual(merged.content.at(-1), text('continue'));
	assert.deepEqual(merged.content.slice(0, -1), atLimit.at(-1).content);
	messages.forEach((m, i) => assert.equal(m.role, i % 2 === 0 ? 'user' : 'assistant'));
});

test('abort while the card is open records nothing', async () => {
	const controller = new AbortController();
	const send = scripted([reply([propose('p1')], 'tool_use'), reply([text('never')])]);
	const book = fakeBook();
	const confirm = async () => {
		controller.abort();
		return true;
	};
	const chat = createConversation({ send, book, confirm });
	await assert.rejects(chat.ask('buy', { signal: controller.signal }), (e) => e.name === 'AbortError');
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
	assert.deepEqual(chat.messages(), []);
	assert.equal(send.requests.length, 1);
});

test('a record call after the abort is refused even if the confirmation arrives late', async () => {
	const controller = new AbortController();
	const send = scripted([reply([propose('p1')], 'tool_use')]);
	const book = fakeBook({
		preview: () => {
			controller.abort();
			return { errors: [], entry: 'BOOKED' };
		},
	});
	const chat = createConversation({ send, book, confirm: async () => true });
	await assert.rejects(chat.ask('buy', { signal: controller.signal }), (e) => e.name === 'AbortError');
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
});

test('an abort during send rolls back and no tool runs', async () => {
	const controller = new AbortController();
	const send = scripted([
		() => {
			controller.abort();
			return reply([toolUse('t1')], 'tool_use');
		},
	]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: async () => true });
	await assert.rejects(chat.ask('q', { signal: controller.signal }), (e) => e.name === 'AbortError');
	assert.deepEqual(book.calls, []);
	assert.deepEqual(chat.messages(), []);
});

test('an abort between tools skips the remaining tools', async () => {
	const controller = new AbortController();
	const send = scripted([reply([toolUse('a'), toolUse('b')], 'tool_use')]);
	const book = fakeBook({
		context: () => {
			controller.abort();
			return {};
		},
	});
	const chat = createConversation({ send, book, confirm: async () => true });
	await assert.rejects(chat.ask('q', { signal: controller.signal }), (e) => e.name === 'AbortError');
	assert.equal(book.calls.length, 1);
	assert.deepEqual(chat.messages(), []);
});

test('an aborted signal before the question changes nothing', async () => {
	const controller = new AbortController();
	controller.abort();
	const send = scripted([]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	await assert.rejects(chat.ask('q', { signal: controller.signal }), (e) => e.name === 'AbortError');
	assert.equal(send.requests.length, 0);
	assert.deepEqual(chat.messages(), []);
});

test('a conflict at record time reaches the model', async () => {
	const send = scripted([reply([propose('p1')], 'tool_use'), reply([text('sorry')])]);
	const book = fakeBook({
		record: () => {
			throw new Error('Another session changed your portfolio');
		},
	});
	const chat = createConversation({ send, book, confirm: async () => true });
	assert.deepEqual(await chat.ask('buy', {}), { status: 'done' });
	const block = send.requests[1].messages.at(-1).content[0];
	assert.equal(block.is_error, true);
	assert.match(block.content, /Another session changed your portfolio/);
});

test('SessionChanged rolls back and propagates', async () => {
	const send = scripted([reply([propose('p1')], 'tool_use')]);
	const changed = Object.assign(new Error('session changed'), { name: 'SessionChanged' });
	const book = fakeBook({
		record: () => {
			throw changed;
		},
	});
	const chat = createConversation({ send, book, confirm: async () => true });
	await assert.rejects(chat.ask('buy', {}), changed);
	assert.deepEqual(chat.messages(), []);
});

test('a second question while one is running is an error', async () => {
	let release;
	const gate = new Promise((r) => (release = r));
	const send = scripted([() => gate.then(() => reply([text('a')])), reply([text('b')])]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	const first = chat.ask('one', {});
	await assert.rejects(chat.ask('two', {}), /already/i);
	release();
	assert.deepEqual(await first, { status: 'done' });
	assert.deepEqual(await chat.ask('three', {}), { status: 'done' });
});

test('messages returns a copy the caller cannot use to change the history', async () => {
	const send = scripted([reply([text('a')])]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	await chat.ask('q', {});
	const view = chat.messages();
	view[0].content[0].text = 'tampered';
	view.pop();
	assert.deepEqual(chat.messages()[0], { role: 'user', content: [text('q')] });
	assert.equal(chat.messages().length, 2);
});

test('an empty reply is no answer: the question is rolled back and the conversation goes on', async () => {
	const empties = [
		reply([], 'end_turn'),
		reply([], 'max_tokens'),
		reply([], 'pause_turn'),
		reply([text('')], 'end_turn'),
		reply([text('  \n'), text('')], 'max_tokens'),
	];
	for (const empty of empties) {
		const send = scripted([reply([text('first')]), empty, reply([text('third')])]);
		const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
		await chat.ask('q1', {});
		const before = chat.messages();
		assert.deepEqual(await chat.ask('q2', {}), { status: 'truncated' });
		assert.deepEqual(chat.messages(), before);
		assert.deepEqual(await chat.ask('q3', {}), { status: 'done' });
		const sent = send.requests[2].messages;
		assert.deepEqual(sent.map((m) => m.role), ['user', 'assistant', 'user']);
		assert.deepEqual(sent.at(-1), { role: 'user', content: [text('q3')] });
	}
});

test('a reply with a block other than empty text is kept', async () => {
	const thinking = { type: 'thinking', thinking: '', signature: 's' };
	const send = scripted([reply([thinking, text('')])]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	assert.deepEqual(await chat.ask('q', {}), { status: 'done' });
	assert.equal(chat.messages().length, 2);
});

test('a card that is never answered does not hold the conversation after an abort', async () => {
	const controller = new AbortController();
	const send = scripted([reply([propose('p1')], 'tool_use'), reply([text('fine')])]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm: () => new Promise(() => {}) });
	const pending = chat.ask('buy', { signal: controller.signal });
	setTimeout(() => controller.abort(), 10);
	await assert.rejects(pending, (e) => e.name === 'AbortError');
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
	assert.deepEqual(chat.messages(), []);
	assert.deepEqual(await chat.ask('again', {}), { status: 'done' });
});

test('a send that never settles does not hold the conversation after an abort', async () => {
	const controller = new AbortController();
	let lateResolve;
	const send = scripted([
		() => new Promise((resolve) => (lateResolve = resolve)),
		reply([text('fine')]),
	]);
	const chat = createConversation({ send, book: fakeBook(), confirm: async () => true });
	const pending = chat.ask('q', { signal: controller.signal });
	setTimeout(() => controller.abort(), 10);
	await assert.rejects(pending, (e) => e.name === 'AbortError');
	assert.deepEqual(chat.messages(), []);
	assert.deepEqual(await chat.ask('again', {}), { status: 'done' });
	lateResolve(reply([toolUse('late')], 'tool_use'));
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(chat.messages().length, 2);
});

test('a book call that never settles does not hold the conversation after an abort', async () => {
	const controller = new AbortController();
	const send = scripted([reply([toolUse('t1')], 'tool_use'), reply([text('fine')])]);
	const book = fakeBook({ context: () => new Promise(() => {}) });
	const chat = createConversation({ send, book, confirm: async () => true });
	const pending = chat.ask('q', { signal: controller.signal });
	setTimeout(() => controller.abort(), 10);
	await assert.rejects(pending, (e) => e.name === 'AbortError');
	assert.deepEqual(chat.messages(), []);
	assert.deepEqual(await chat.ask('again', {}), { status: 'done' });
});

test('record is refused when the abort lands after the card was answered yes', async () => {
	// The signal turns aborted the moment the card's promise has resolved true, before the
	// recording step runs; no abort event is dispatched for it.
	let aborted = false;
	const signal = {
		get aborted() {
			return aborted;
		},
		addEventListener() {},
		removeEventListener() {},
	};
	const confirm = () => {
		const answer = Promise.resolve(true);
		answer.then(() => {
			aborted = true;
		});
		return answer;
	};
	const send = scripted([reply([propose('p1')], 'tool_use')]);
	const book = fakeBook();
	const chat = createConversation({ send, book, confirm });
	await assert.rejects(chat.ask('buy', { signal }), (e) => e.name === 'AbortError');
	assert.equal(book.calls.some((c) => c[0] === 'record'), false);
	assert.deepEqual(chat.messages(), []);
});
