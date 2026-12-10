import { test } from 'node:test';
import assert from 'node:assert/strict';

const {
	createAssistant,
	createSseParser,
	newState,
	UNSEEN_PROPOSAL,
	CONVERSATION_FULL,
	LIMIT_REACHED,
	UNAVAILABLE,
	CONFLICT,
	OUTCOMES,
	pendingPhase
} = await import('../src/lib/assistant.js');

const frame = (event) => `event: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`;
const encoder = new TextEncoder();

/** A 200 event stream whose body arrives as `pieces` (strings or bytes) in turn. */
function stream(pieces) {
	return new Response(
		new ReadableStream({
			start(controller) {
				for (const piece of pieces) controller.enqueue(typeof piece === 'string' ? encoder.encode(piece) : piece);
				controller.close();
			}
		}),
		{ status: 200, headers: { 'Content-Type': 'text/event-stream' } }
	);
}

const events = (list) => stream(list.map(frame));

const failure = (status, detail) =>
	new Response(JSON.stringify(detail === undefined ? {} : { detail }), {
		status,
		headers: { 'Content-Type': 'application/json' }
	});

/** An assistant whose server answers with `answers` in turn; every request is recorded. */
function connect(answers, options = {}) {
	const calls = [];
	const queue = [...answers];
	const changed = [];
	const assistant = createAssistant({
		request: async (path, init) => {
			calls.push({ path, init, body: init.body ? JSON.parse(init.body) : null });
			const next = queue.shift();
			if (!next) throw new Error(`unexpected request to ${path}`);
			return typeof next === 'function' ? next(init) : next;
		},
		onBookChanged: () => changed.push(true),
		...options
	});
	return { assistant, state: assistant.state, calls, changed };
}

const PROPOSAL = {
	type: 'proposal',
	id: 'p1',
	summary: { kind: 'buy', title: 'Buy 10 WRLD', lines: ['Alpha', '107.08 USD'] },
	entry: '2026-12-09 * "Buy WRLD"\n  Assets:Broker:Alpha:WRLD  10 WRLD {107.08 USD}\n  Equity:Funding:Alpha\n'
};

const asking = [
	{ type: 'conversation', id: 'c1' },
	{ type: 'activity', label: 'Read holdings view' },
	{ type: 'text', text: 'I prepared the buy.' },
	PROPOSAL,
	{ type: 'done', status: 'proposal' }
];

test('parses SSE frames split across chunks', () => {
	const wire = frame({ type: 'text', text: 'Hello' }) + ': keep-alive\n\n' + frame({ type: 'done', status: 'done' });
	const expected = [
		{ type: 'text', text: 'Hello' },
		{ type: 'done', status: 'done' }
	];
	// Every split point, including the middle of a field name and between the two newlines.
	for (let cut = 1; cut < wire.length; cut += 1) {
		const parser = createSseParser();
		assert.deepEqual([...parser.push(wire.slice(0, cut)), ...parser.push(wire.slice(cut))], expected);
	}
	const crlf = createSseParser();
	assert.deepEqual(crlf.push(wire.replaceAll('\n', '\r\n')), expected, 'CRLF line endings are read too');
	assert.deepEqual(crlf.push('event: text\ndata: {not json}\n\n'), [], 'a frame that is not JSON is skipped');
});

test('parses SSE frames split across chunks of bytes, even inside a character', async () => {
	const bytes = encoder.encode(frame({ type: 'text', text: 'Cotización en dólares' }) + frame({ type: 'done', status: 'done' }));
	const cut = bytes.indexOf(0xc3) + 1; // between the two bytes of the first accented letter
	const { assistant, state } = connect([stream([bytes.slice(0, cut), bytes.slice(cut, cut + 7), bytes.slice(cut + 7)])]);
	await assistant.ask('How are the rates?');
	assert.equal(state.items.at(-1).text, 'Cotización en dólares');
	assert.equal(state.busy, false);
});

test('a proposal event opens the card and disables input', async () => {
	const { assistant, state, calls } = connect([events(asking)]);
	assert.equal(assistant.canAsk(), true);
	await assistant.ask('Record a buy of 10 WRLD');
	assert.equal(state.conversationId, 'c1');
	assert.deepEqual(
		state.items.map((i) => i.kind),
		['user', 'activity', 'assistant', 'card']
	);
	assert.equal(state.items[1].text, 'Read holdings view');
	const card = state.items.at(-1);
	assert.equal(card.proposalId, 'p1');
	assert.equal(card.entry, PROPOSAL.entry);
	assert.deepEqual(card.summary, { title: 'Buy 10 WRLD', lines: ['Alpha', '107.08 USD'] });
	assert.equal(card.outcome, null);
	assert.equal(state.busy, false);
	assert.equal(assistant.canAsk(), false, 'the card has to be answered first');
	assert.equal(await assistant.ask('And another one'), false);
	assert.equal(calls.length, 1, 'nothing is sent while the card is open');
});

test('record and discard continue the same reply stream', async () => {
	const recorded = events([
		{ type: 'decision', status: 'recorded' },
		{ type: 'text', text: 'Done: ' },
		{ type: 'text', text: 'it is in your journal.' },
		{ type: 'done', status: 'done' }
	]);
	const { assistant, state, calls, changed } = connect([events(asking), recorded]);
	await assistant.ask('Record a buy');
	await assistant.decide(true);

	assert.equal(calls[1].path, '/api/me/assistant/proposals/p1/record');
	assert.equal(calls[1].init.method, 'POST');
	const card = state.items.find((i) => i.kind === 'card');
	assert.equal(card.outcome, 'recorded');
	assert.equal(OUTCOMES[card.outcome], 'assistant.outcome.recorded');
	assert.equal(state.items.at(-1).kind, 'assistant');
	assert.equal(state.items.at(-1).text, 'Done: it is in your journal.');
	assert.equal(state.conversationId, 'c1');
	assert.equal(changed.length, 1, 'the views are refreshed after a recorded entry');
	assert.equal(assistant.canAsk(), true);

	await assistant.ask('Thanks');
	assert.equal(calls[2].path, '/api/me/assistant/messages');
	assert.equal(calls[2].body.conversation_id, 'c1', 'the next question stays in the conversation');
});

test('discard and conflict settle the card with their own outcome', async () => {
	const discard = connect([events(asking), events([{ type: 'decision', status: 'declined' }, { type: 'done', status: 'done' }])]);
	await discard.assistant.ask('Buy');
	await discard.assistant.decide(false);
	assert.equal(discard.calls[1].path, '/api/me/assistant/proposals/p1/discard');
	assert.equal(OUTCOMES[discard.state.items.find((i) => i.kind === 'card').outcome], 'assistant.outcome.declined');
	assert.equal(discard.changed.length, 0);

	const conflict = connect([events(asking), events([{ type: 'decision', status: 'conflict' }, { type: 'done', status: 'done' }])]);
	await conflict.assistant.ask('Buy');
	await conflict.assistant.decide(true);
	assert.equal(OUTCOMES[conflict.state.items.find((i) => i.kind === 'card').outcome], CONFLICT);
	assert.equal(CONFLICT, 'assistant.outcome.conflict');
	assert.equal(conflict.changed.length, 0);
});

test('the buttons answer once', async () => {
	let release;
	const slow = new Response(
		new ReadableStream({
			start(controller) {
				release = () => {
					controller.enqueue(encoder.encode(frame({ type: 'decision', status: 'recorded' }) + frame({ type: 'done', status: 'done' })));
					controller.close();
				};
			}
		}),
		{ status: 200 }
	);
	const { assistant, state, calls } = connect([events(asking), slow]);
	await assistant.ask('Buy');
	const first = assistant.decide(true);
	assert.equal(state.items.find((i) => i.kind === 'card').sending, true);
	await assistant.decide(true);
	await assistant.decide(false);
	assert.equal(calls.length, 2, 'a second press sends nothing');
	release();
	await first;
	assert.equal(state.items.find((i) => i.kind === 'card').sending, false);
});

test('declined shows the fixed message as an assistant line', async () => {
	const message = 'I can only help with your portfolio.';
	const { assistant, state } = connect([
		events([{ type: 'conversation', id: 'c9' }, { type: 'declined', message }])
	]);
	await assistant.ask('What is the weather?');
	assert.deepEqual(
		state.items.map((i) => [i.kind, i.text]),
		[
			['user', 'What is the weather?'],
			['assistant', message]
		]
	);
	assert.equal(state.busy, false);
	assert.equal(assistant.canAsk(), true);
});

test('an error event ends the turn with its message', async () => {
	const { assistant, state } = connect([events([{ type: 'conversation', id: 'c1' }, { type: 'error', message: 'the assistant is busy; try again shortly' }])]);
	await assistant.ask('Hi');
	assert.deepEqual(state.items.at(-1), { id: state.items.at(-1).id, kind: 'error', text: 'the assistant is busy; try again shortly' });
	assert.equal(state.busy, false);
});

test('stop aborts and the next question starts clean', async () => {
	let signal;
	let push;
	const open = (init) => {
		signal = init.signal;
		return new Response(
			new ReadableStream({
				start(controller) {
					push = (text) => controller.enqueue(encoder.encode(text));
				}
			}),
			{ status: 200 }
		);
	};
	const { assistant, state, calls } = connect([open, events([{ type: 'text', text: 'Second answer.' }, { type: 'done', status: 'done' }])]);
	const first = assistant.ask('A long question');
	await new Promise((resolve) => setTimeout(resolve, 0));
	push(frame({ type: 'conversation', id: 'c1' }) + frame({ type: 'text', text: 'Partial' }));
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(state.busy, true);
	assert.equal(state.items.at(-1).text, 'Partial');

	assistant.stop();
	assert.equal(signal.aborted, true, 'the request is aborted');
	assert.equal(state.busy, false);
	assert.equal(state.items.some((i) => i.kind === 'card'), false, 'no half card');
	assert.equal(assistant.canAsk(), true);
	push(frame({ type: 'text', text: ' late words' }));
	await first;
	assert.equal(state.items.at(-1).text, 'Partial', 'what arrives after the stop is dropped');

	await assistant.ask('Next question');
	assert.equal(calls[1].body.conversation_id, 'c1', 'the conversation continues');
	assert.equal(state.items.at(-1).text, 'Second answer.');
	assert.equal(state.busy, false);
});

test('stopping an answer to a card settles it as unknown', async () => {
	const pending = () => new Response(new ReadableStream({ start() {} }), { status: 200 });
	const { assistant, state, changed } = connect([events(asking), pending]);
	await assistant.ask('Buy');
	const deciding = assistant.decide(true);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assistant.stop();
	await deciding;
	const card = state.items.find((i) => i.kind === 'card');
	assert.equal(card.sending, false);
	assert.equal(card.outcome, 'unknown');
	assert.equal(changed.length, 1, 'the entry may have been recorded, so the views are read again');
	assert.equal(assistant.canAsk(), true);
});

test('a stream that ends without a closing event says so', async () => {
	const { assistant, state } = connect([events([{ type: 'conversation', id: 'c1' }, { type: 'text', text: 'Half' }])]);
	await assistant.ask('Hi');
	assert.equal(state.items.at(-1).kind, 'error');
	assert.equal(state.busy, false);
});

test('status errors show fixed lines', async () => {
	const lines = async (status, detail) => {
		const { assistant, state } = connect([failure(status, detail)]);
		await assistant.ask('Hi');
		return { state, last: state.items.at(-1) };
	};
	assert.equal((await lines(429, 'daily question limit reached: 20 per day')).last.text, LIMIT_REACHED);
	assert.equal(LIMIT_REACHED, 'assistant.error.limitReached');
	assert.equal((await lines(503, 'the assistant is not available')).last.text, UNAVAILABLE);
	assert.equal(UNAVAILABLE, 'assistant.error.unavailable');
	assert.equal((await lines(422, 'text must be text')).last.text, 'text must be text');
	assert.equal((await lines(422, ['a list'])).last.text, 'assistant.error.notSent');
	assert.equal((await lines(413)).last.text, 'assistant.error.tooLong');
	const { last, state } = await lines(500, 'Traceback (most recent call last)');
	assert.equal(last.text, 'assistant.error.unreachable');
	const failed = (await lines(418)).last;
	assert.deepEqual([failed.text, failed.params], ['assistant.error.requestFailed', { status: 418 }]);
	assert.equal(state.busy, false);
});

test('a 409 for a message shows the line for an entry the person has not seen', async () => {
	// A proposal the client did not see: the person stopped the stream before it arrived.
	const { assistant, state } = connect([failure(409, 'an entry awaits your answer: record or discard it first')]);
	await assistant.ask('More');
	assert.deepEqual(
		state.items.map((i) => [i.kind, i.text]),
		[
			['user', 'More'],
			['error', UNSEEN_PROPOSAL]
		]
	);
	assert.equal(UNSEEN_PROPOSAL, 'assistant.error.unseenProposal');
});

test('a 409 for a full conversation says so', async () => {
	const { assistant, state } = connect([failure(409, 'this conversation is full: start a new one')]);
	await assistant.ask('More');
	assert.deepEqual(
		state.items.map((i) => [i.kind, i.text]),
		[
			['user', 'More'],
			['error', CONVERSATION_FULL]
		]
	);
	assert.equal(CONVERSATION_FULL, 'assistant.error.conversationFull');
});

test('a 403 sends the person back to the consent screen', async () => {
	let forbidden = 0;
	const { assistant, state } = connect([failure(403, 'the assistant is off or its consent text changed')], { onForbidden: () => (forbidden += 1) });
	await assistant.ask('Hi');
	assert.equal(state.consentNeeded, true);
	assert.equal(forbidden, 1);
	assert.equal(assistant.canAsk(), false);
	assistant.consentGiven();
	assert.equal(assistant.canAsk(), true);
});

test('a 403 gives the message back and leaves no orphan in the transcript', async () => {
	const { assistant, state } = connect([failure(403, 'the assistant is off or its consent text changed')]);
	await assistant.ask('  What is my allocation?  ');
	assert.equal(state.returned, 'What is my allocation?');
	assert.deepEqual(state.items, []);
	assert.equal(state.busy, false);
});

test('a refusal other than 403 keeps the message in the transcript', async () => {
	const { assistant, state } = connect([failure(429, 'daily question limit reached')]);
	await assistant.ask('Hi');
	assert.equal(state.returned, null);
	assert.equal(state.items[0].text, 'Hi');
});

test('a 403 for a decision keeps the card open and the transcript as it is', async () => {
	const { assistant, state } = connect([events(asking), failure(403, 'the assistant is off or its consent text changed')]);
	await assistant.ask('Buy');
	const before = state.items.length;
	await assistant.decide(true);
	assert.equal(state.consentNeeded, true);
	assert.equal(state.returned, null);
	assert.equal(state.items.length, before);
	const card = state.items.find((i) => i.kind === 'card');
	assert.equal(card.outcome, null);
	assert.equal(card.sending, false);
});

test('a 404 for a decision settles the card and starts a new conversation next time', async () => {
	const { assistant, state, calls } = connect([events(asking), failure(404, 'no such conversation'), events([{ type: 'conversation', id: 'c2' }, { type: 'done', status: 'done' }])]);
	await assistant.ask('Buy');
	await assistant.decide(true);
	assert.equal(state.items.find((i) => i.kind === 'card').outcome, 'gone');
	assert.equal(state.conversationId, null);
	assert.equal(assistant.canAsk(), true);
	await assistant.ask('Again');
	assert.equal(calls[2].body.conversation_id, undefined);
	assert.equal(state.conversationId, 'c2');
});

test('a 404 for the conversation starts a new one next time', async () => {
	const { assistant, state, calls } = connect([events([{ type: 'conversation', id: 'c1' }, { type: 'done', status: 'done' }]), failure(404, 'no such conversation'), events([{ type: 'conversation', id: 'c2' }, { type: 'done', status: 'done' }])]);
	await assistant.ask('One');
	await assistant.ask('Two');
	assert.equal(state.conversationId, null);
	assert.equal(state.items.at(-1).text, 'assistant.error.conversationGone');
	await assistant.ask('Three');
	assert.equal(calls[2].body.conversation_id, undefined);
	assert.equal(state.conversationId, 'c2');
});

test('a failed answer to a card leaves it open to try again', async () => {
	const { assistant, state } = connect([events(asking), failure(503, 'the assistant is not available')]);
	await assistant.ask('Buy');
	await assistant.decide(true);
	const card = state.items.find((i) => i.kind === 'card');
	assert.equal(card.outcome, null);
	assert.equal(card.sending, false);
	assert.equal(state.items.at(-1).text, UNAVAILABLE);
});

test('a card that was already answered is settled', async () => {
	const { assistant, state } = connect([events(asking), failure(409, 'this entry was already answered')]);
	await assistant.ask('Buy');
	await assistant.decide(true);
	assert.equal(OUTCOMES[state.items.find((i) => i.kind === 'card').outcome], 'assistant.outcome.answered');
	assert.equal(assistant.canAsk(), true);
});

test('new conversation closes the current one and clears the state', async () => {
	const { assistant, state, calls } = connect([events(asking), failure(500)]);
	await assistant.ask('Buy');
	await assistant.reset();
	assert.equal(calls[1].path, '/api/me/assistant/conversations/c1/close');
	assert.equal(calls[1].init.method, 'POST');
	assert.deepEqual(state.items, []);
	assert.equal(state.conversationId, null);
	assert.equal(state.busy, false);
	assert.equal(assistant.canAsk(), true);
});

test('new conversation ignores a failed close', async () => {
	const closeFails = () => {
		throw new Error('offline');
	};
	const { assistant, state } = connect([events(asking), closeFails]);
	await assistant.ask('Buy');
	await assistant.reset();
	assert.deepEqual(state.items, []);
});

test('a conversation belongs to the account that started it', async () => {
	const { assistant, state, calls } = connect([events(asking)]);
	assistant.adopt('u1');
	await assistant.ask('Buy');
	assistant.adopt('u1');
	assert.equal(state.items.length, 4, 'the same account keeps its conversation');
	assistant.adopt('u2');
	assert.deepEqual(state.items, []);
	assert.equal(state.conversationId, null);
	assert.equal(calls.length, 1, 'nothing is sent for the previous account');
});

test('forgetting the account drops the conversation wherever the app is', async () => {
	globalThis.$state = (value) => value;
	const { chat, adopt } = await import('../src/lib/assistant.svelte.js');
	const { clearAccount } = await import('../src/lib/account.svelte.js');
	adopt('u1');
	chat.items.push({ id: 1, kind: 'user', text: 'What do I hold?' });
	chat.conversationId = 'c1';
	chat.consentNeeded = true;
	clearAccount();
	assert.deepEqual({ ...chat }, newState());
});

test('a fresh state has nothing in it', () => {
	assert.deepEqual(newState(), { items: [], busy: false, conversationId: null, consentNeeded: false, returned: null, owner: null });
});

test('pendingPhase says what is under way while the state is busy', async () => {
	assert.equal(pendingPhase(newState()), null);

	let release;
	const gate = new Promise((resolve) => (release = resolve));
	const slow = () => gate.then(() => events([{ type: 'done', status: 'done' }]));
	const { assistant, state } = connect([slow]);
	const asked = assistant.ask('Hi');
	assert.equal(pendingPhase(state), 'thinking', 'from the moment the question is sent');
	release();
	await asked;
	assert.equal(pendingPhase(state), null);

	state.busy = true;
	state.items.push({ id: 90, kind: 'activity', text: 'Read holdings view' });
	assert.equal(pendingPhase(state), 'thinking', 'a tool pause is not silent');
	state.items.push({ id: 91, kind: 'assistant', text: 'Partial' });
	assert.equal(pendingPhase(state), 'streaming');
});

test('pendingPhase tells a recording from a discarding card', async () => {
	for (const [record, expected] of [
		[true, 'recording'],
		[false, 'discarding']
	]) {
		let release;
		const gate = new Promise((resolve) => (release = resolve));
		const { assistant, state } = connect([events(asking), () => gate.then(() => events([{ type: 'done', status: 'done' }]))]);
		await assistant.ask('Buy');
		const deciding = assistant.decide(record);
		assert.equal(pendingPhase(state), expected);
		release();
		await deciding;
		assert.equal(pendingPhase(state), null);
	}
});

test('stopping clears the phase', async () => {
	const { assistant, state } = connect([() => new Promise(() => {})]);
	assistant.ask('Hi');
	assert.equal(pendingPhase(state), 'thinking');
	assistant.stop();
	assert.equal(pendingPhase(state), null);
});
