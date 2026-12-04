// The assistant page's conversation state machine: the transcript, the confirm card, the
// per-conversation and per-question guards, and the way outcomes and errors become transcript
// entries. It has no framework dependency: `state` is the object it mutates (reactive in the
// app, plain in tests) and the conversation comes from an injected factory.
//
// Two guards keep late events away from the transcript. Every conversation has a generation
// number, which moves on when the conversation is dropped. Every question has an abort
// controller, held only while the question runs: streamed text, tool activity and the card of a
// question that was stopped, finished or dropped do nothing.

const ACTIVITY = {
	get_book_context: 'Reading the book context',
	get_view: 'Reading a view',
	list_transactions: 'Listing transactions',
	run_query: 'Running a query',
	propose_transaction: 'Checking a draft entry',
};

const STATUS_NOTES = {
	refused: 'The assistant declined to answer that.',
	truncated: 'The reply was cut short. Try asking in a different way.',
	limit: 'The assistant used its step limit on this question. Ask again to continue.',
};

const KEPT_NOTE = 'Entries recorded during that question stay in this chat’s copy of the book.';

/**
 * Builds a session over `state`, an object with `items` (array of `{id, kind, text}` where kind
 * is 'user' | 'assistant' | 'activity' | 'recorded' | 'note' | 'error'), `busy`, `pending`
 * (`{entry, summary}` or null), `available` and `reason`.
 *
 * `start(hooks)` returns a conversation, `{ask(text, {signal}) -> Promise<{status}>}`, wired
 * to `hooks`: `onText(delta)`, `onActivity({name})`, `confirm(card) -> Promise<boolean>` and
 * `onRecorded(entry)`, which the book calls after an entry was written. `describeError(error)`
 * is the person-facing line for a failed request.
 * @param {{state: object, start: Function, describeError: (e: unknown) => string}} deps
 */
export function createSession({ state, start, describeError }) {
	let generation = 0;
	let nextId = 1;
	let conversation = null;
	/** The abort controller of the question being answered, or null between questions. */
	let controller = null;
	let settleCard = null;
	/** The identity the current conversation began under, or null before one did. */
	let identity = null;
	/** The identity the open portfolio has now. */
	let currentKey = null;
	/** Entries recorded by the question being answered. */
	let recorded = 0;
	/** The assistant entry that streamed text is appended to. */
	let streaming = null;

	function add(kind, text) {
		state.items.push({ id: nextId++, kind, text });
		// The entry as the state holds it, so appending to its text is seen by whoever watches it.
		return state.items[state.items.length - 1];
	}

	function closeCard(answer) {
		const settle = settleCard;
		settleCard = null;
		state.pending = null;
		settle?.(answer);
	}

	function open() {
		const gen = generation;
		const inQuestion = () => gen === generation && controller !== null && !controller.signal.aborted;
		return start({
			onText(delta) {
				if (!inQuestion() || !delta) return;
				if (!streaming) streaming = add('assistant', '');
				streaming.text += delta;
			},
			onActivity({ name }) {
				if (!inQuestion()) return;
				streaming = null;
				add('activity', ACTIVITY[name] ?? 'Working');
			},
			confirm(card) {
				return new Promise((resolve) => {
					if (!inQuestion()) return resolve(false);
					settleCard = resolve;
					state.pending = card;
				});
			},
			onRecorded(entry) {
				if (gen !== generation) return;
				recorded += 1;
				add('recorded', entry);
			},
		});
	}

	function reset() {
		stop();
		generation += 1;
		conversation = null;
		controller = null;
		identity = null;
		recorded = 0;
		streaming = null;
		state.items = [];
		state.busy = false;
	}

	function stop() {
		controller?.abort();
		closeCard(false);
	}

	async function ask(text) {
		const question = String(text ?? '').trim();
		if (!question || state.busy || state.pending || !state.available) return;
		const gen = generation;
		identity ??= currentKey;
		conversation ??= open();
		const mine = new AbortController();
		controller = mine;
		streaming = null;
		recorded = 0;
		state.busy = true;
		add('user', question);
		try {
			const { status } = await conversation.ask(question, { signal: mine.signal });
			if (gen !== generation) return;
			if (status in STATUS_NOTES) {
				add('note', STATUS_NOTES[status]);
				if (status !== 'limit' && recorded > 0) add('note', KEPT_NOTE);
			}
		} catch (e) {
			if (gen !== generation) return;
			if (mine.signal.aborted) add('note', 'Stopped.');
			else add('error', describeError(e));
			if (recorded > 0) add('note', KEPT_NOTE);
		} finally {
			if (gen === generation) {
				state.busy = false;
				controller = null;
				streaming = null;
			}
		}
	}

	/** Answers the confirm card: `true` records the entry shown, anything else discards it. */
	function decide(yes) {
		if (!state.pending) return;
		if (yes !== true) add('note', 'Entry discarded.');
		closeCard(yes === true);
	}

	/**
	 * Follows the open portfolio and the site's configuration: `key` is the portfolio's identity,
	 * `ready` whether the vault and the configuration have loaded, `own` whether a guest or
	 * account portfolio is open and `enabled` whether the site offers the demo assistant. A
	 * change of identity drops the conversation.
	 */
	function sync({ key, ready, own, enabled }) {
		currentKey = key;
		if (identity !== null && identity !== key) reset();
		if (!ready) {
			state.available = false;
			state.reason = 'loading';
		} else if (own) {
			state.available = false;
			state.reason = 'own-book';
		} else if (!enabled) {
			state.available = false;
			state.reason = 'disabled';
		} else {
			state.available = true;
			state.reason = null;
		}
	}

	return { ask, decide, stop, reset, sync };
}
