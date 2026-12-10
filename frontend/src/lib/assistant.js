/**
 * The conversation with the assistant, without the framework: the Server-Sent Events parser and
 * the state machine that turns the server's events into a transcript. `assistant.svelte.js`
 * binds it to reactive state and the authenticated transport.
 *
 * The routes and the events are described in backend/assistant.py. A request answers with a
 * stream of events: `conversation`, `decision` (the outcome of Record or Discard), `text`,
 * `activity`, `proposal` and then exactly one of `done`, `declined` and `error`.
 *
 * `state.items` is the transcript. Each item has an `id` and a `kind`:
 * - `user` and `assistant` carry `text`, shown as plain text;
 * - `activity` carries the label of what the assistant read;
 * - `error` carries a line to show: a message key (with `params` for its placeholders) or text
 *   the server sent;
 * - `card` is an entry the assistant proposes: `proposalId`, `entry`, `summary`, `sending`
 *   (Record or Discard was pressed and the answer is under way), `deciding` (`record` or `discard`,
 *   which of the two) and `outcome` (null while the card waits for an answer, otherwise a key
 *   of `OUTCOMES`).
 *
 * `returned` holds the text of a message the server refused because consent is needed: the
 * composer takes it back, so the person does not retype it after agreeing.
 *
 * Only one card can wait at a time, and nothing can be asked while it does: the server takes no
 * new message while a proposal of the conversation awaits its answer.
 *
 * Stopping a stream only ends the reading here. The server finishes the turn and saves it, so
 * the next question continues in the same conversation.
 */

const ROOT = '/api/me/assistant';

/*
 * Messages are catalog keys (namespace `assistant`); the page translates them with `t()`.
 * Text the server sends (a `detail`, a `declined` or `error` message) is stored as it arrives.
 */

/** The composer's placeholder while a card waits for its answer. */
export const ANSWER_FIRST = 'assistant.answerFirst';
export const UNSEEN_PROPOSAL = 'assistant.error.unseenProposal';
export const CONVERSATION_FULL = 'assistant.error.conversationFull';
export const CONVERSATION_GONE = 'assistant.error.conversationGone';
export const LIMIT_REACHED = 'assistant.error.limitReached';
export const UNAVAILABLE = 'assistant.error.unavailable';
export const TOO_LONG = 'assistant.error.tooLong';
export const NOT_SENT = 'assistant.error.notSent';
export const SESSION_EXPIRED = 'assistant.error.sessionExpired';
export const CONNECTION_CUT = 'assistant.error.connectionCut';
export const CONFLICT = 'assistant.outcome.conflict';
export const SERVER_UNREACHABLE = 'assistant.error.unreachable';
export const REQUEST_FAILED = 'assistant.error.requestFailed';

/** What a card says once it is settled, by outcome (catalog keys). */
export const OUTCOMES = {
	recorded: 'assistant.outcome.recorded',
	declined: 'assistant.outcome.declined',
	conflict: CONFLICT,
	answered: 'assistant.outcome.answered',
	gone: 'assistant.outcome.gone',
	unknown: 'assistant.outcome.unknown'
};

/** Outcomes after which the entry may be in the book. */
const MAY_HAVE_CHANGED_BOOK = new Set(['recorded', 'unknown']);

/** @returns {{items: any[], busy: boolean, conversationId: string | null, consentNeeded: boolean, returned: string | null, owner: string | null}} */
export function newState() {
	return { items: [], busy: false, conversationId: null, consentNeeded: false, returned: null, owner: null };
}

/**
 * What the transcript should say is under way while `state.busy`, so the page is never silent:
 * `thinking` (the request is out, or a tool is being used, and no reply text is growing),
 * `recording` or `discarding` (a card's answer is being sent), `streaming` (the last item is a
 * reply that is still growing), or null when nothing is under way.
 * @param {ReturnType<typeof newState>} state
 * @returns {'thinking' | 'recording' | 'discarding' | 'streaming' | null}
 */
export function pendingPhase(state) {
	if (!state.busy) return null;
	const card = state.items.find((i) => i.kind === 'card' && i.sending);
	if (card) return card.deciding === 'discard' ? 'discarding' : 'recording';
	return state.items.at(-1)?.kind === 'assistant' ? 'streaming' : 'thinking';
}

/**
 * Reads Server-Sent Events from text that arrives in pieces. A frame ends at a blank line; its
 * `data` is a JSON object, whose `type` (or else the frame's `event` name) is the event's type.
 * A frame that is a comment or not a JSON object is skipped.
 */
export function createSseParser() {
	let buffer = '';
	const BOUNDARY = /\r?\n\r?\n/;
	return {
		/** @param {string} chunk @returns {any[]} the events the chunk completes */
		push(chunk) {
			buffer += chunk;
			const found = [];
			for (let match = BOUNDARY.exec(buffer); match; match = BOUNDARY.exec(buffer)) {
				const event = parseFrame(buffer.slice(0, match.index));
				buffer = buffer.slice(match.index + match[0].length);
				if (event) found.push(event);
			}
			return found;
		}
	};
}

function parseFrame(text) {
	let name = null;
	const data = [];
	for (const line of text.split(/\r?\n/)) {
		if (line === '' || line.startsWith(':')) continue;
		const colon = line.indexOf(':');
		const field = colon === -1 ? line : line.slice(0, colon);
		let value = colon === -1 ? '' : line.slice(colon + 1);
		if (value.startsWith(' ')) value = value.slice(1);
		if (field === 'event') name = value;
		else if (field === 'data') data.push(value);
	}
	if (data.length === 0) return null;
	let body;
	try {
		body = JSON.parse(data.join('\n'));
	} catch {
		return null;
	}
	if (body === null || typeof body !== 'object' || Array.isArray(body)) return null;
	const type = typeof body.type === 'string' ? body.type : name;
	return type ? { ...body, type } : null;
}

const asSummary = (summary) => ({
	title: typeof summary?.title === 'string' ? summary.title : '',
	lines: Array.isArray(summary?.lines) ? summary.lines.map(String) : []
});

/**
 * The line that stands for a refused request. Only fixed lines are shown, plus the `detail`
 * the server gives for a message it cannot read (422); other bodies are never shown.
 * @param {number} status
 * @param {any} detail the `detail` of the answer
 * @returns {string | null} a message key or the server's text; null for a status without a fixed line
 */
function refusal(status, detail) {
	if (status === 0) return SERVER_UNREACHABLE;
	if (status === 401) return SESSION_EXPIRED;
	if (status === 413) return TOO_LONG;
	if (status === 422) return typeof detail === 'string' ? detail : NOT_SENT;
	if (status === 429) return LIMIT_REACHED;
	if (status === 503) return UNAVAILABLE;
	if (status >= 500) return SERVER_UNREACHABLE;
	return null;
}

/**
 * @param {{
 *   request: (path: string, init: RequestInit) => Promise<Response>,
 *   state?: ReturnType<typeof newState>,
 *   onBookChanged?: () => void,
 *   onForbidden?: () => void
 * }} deps `request` sends an authenticated request; `state` may be a reactive object, and
 *   everything is read from and written to it; `onBookChanged` runs when an entry was (or may
 *   have been) recorded; `onForbidden` runs when the server says the assistant is off or its
 *   consent text changed.
 */
export function createAssistant({ request, state = newState(), onBookChanged = () => {}, onForbidden = () => {} }) {
	let counter = 0;
	/** The request being read, or null. Late results of an earlier one are dropped. */
	let current = null;

	const add = (item) => void state.items.push({ id: ++counter, ...item });
	const openCard = () => state.items.find((i) => i.kind === 'card' && i.outcome === null);
	const sendingCard = () => state.items.find((i) => i.kind === 'card' && i.sending);

	const canAsk = () => !state.busy && !state.consentNeeded && !openCard();

	function settle(card, outcome) {
		card.sending = false;
		card.outcome = outcome;
		if (MAY_HAVE_CHANGED_BOOK.has(outcome)) onBookChanged();
	}

	/** Applies one event; true when it closes the stream. */
	function apply(event) {
		switch (event.type) {
			case 'conversation':
				if (typeof event.id === 'string') state.conversationId = event.id;
				return false;
			case 'decision': {
				const card = sendingCard();
				if (card && ['recorded', 'declined', 'conflict'].includes(event.status)) settle(card, event.status);
				return false;
			}
			case 'text': {
				if (typeof event.text !== 'string') return false;
				const last = state.items.at(-1);
				if (last?.kind === 'assistant') last.text += event.text;
				else add({ kind: 'assistant', text: event.text });
				return false;
			}
			case 'activity':
				if (typeof event.label === 'string') add({ kind: 'activity', text: event.label });
				return false;
			case 'proposal':
				if (typeof event.id === 'string' && typeof event.entry === 'string') {
					add({ kind: 'card', proposalId: event.id, entry: event.entry, summary: asSummary(event.summary), sending: false, outcome: null });
				}
				return false;
			case 'declined':
				add({ kind: 'assistant', text: typeof event.message === 'string' ? event.message : NOT_SENT });
				return true;
			case 'error':
				add({ kind: 'error', text: typeof event.message === 'string' ? event.message : SERVER_UNREACHABLE });
				return true;
			case 'done':
				return true;
			default:
				return false;
		}
	}

	/** Takes the message just added back out of the transcript, for the composer to offer again. */
	function giveBack() {
		const last = state.items.at(-1);
		if (last?.kind !== 'user') return;
		state.returned = last.text;
		state.items.pop();
	}

	/** Shows why a request was refused before its stream started. */
	function refuse(status, detail, deciding) {
		const card = deciding ? sendingCard() : null;
		if (status === 403) {
			state.consentNeeded = true;
			if (card) card.sending = false;
			else giveBack();
			onForbidden();
			return;
		}
		if (deciding && status === 409) return settle(card, 'answered');
		if (deciding && status === 404) {
			state.conversationId = null;
			return settle(card, 'gone');
		}
		if (card) card.sending = false;
		if (status === 404) {
			state.conversationId = null;
			add({ kind: 'error', text: CONVERSATION_GONE });
		} else if (status === 409) {
			const full = typeof detail === 'string' && detail.includes('conversation is full');
			add({ kind: 'error', text: full ? CONVERSATION_FULL : UNSEEN_PROPOSAL });
		} else {
			const text = refusal(status, detail);
			if (text === null) add({ kind: 'error', text: REQUEST_FAILED, params: { status } });
			else add({ kind: 'error', text });
		}
	}

	/** Sends a request and applies its event stream to the state. */
	async function run(path, body, deciding) {
		const controller = new AbortController();
		current = controller;
		state.busy = true;
		const init = { method: 'POST', signal: controller.signal, headers: { Accept: 'text/event-stream' } };
		if (body !== undefined) {
			init.body = JSON.stringify(body);
			init.headers['Content-Type'] = 'application/json';
		}
		try {
			let res;
			try {
				res = await request(path, init);
			} catch {
				if (current === controller) refuse(0, null, deciding);
				return;
			}
			if (current !== controller) {
				res.body?.cancel().catch(() => {});
				return;
			}
			if (!res.ok || !res.body) {
				const answer = await res.json().catch(() => null);
				if (current === controller) refuse(res.ok ? 502 : res.status, answer?.detail, deciding);
				return;
			}
			const reader = res.body.getReader();
			const decoder = new TextDecoder();
			const parser = createSseParser();
			// A read ends when the request is aborted, even for a body that never yields again.
			const aborted = new Promise((resolve) => controller.signal.addEventListener('abort', () => resolve(null), { once: true }));
			let closed = false;
			for (;;) {
				let chunk;
				try {
					chunk = await Promise.race([reader.read(), aborted]);
				} catch {
					if (current === controller) add({ kind: 'error', text: CONNECTION_CUT });
					return;
				}
				if (current !== controller || chunk === null) {
					reader.cancel().catch(() => {});
					return;
				}
				if (chunk.done) break;
				for (const event of parser.push(decoder.decode(chunk.value, { stream: true }))) {
					if (apply(event)) closed = true;
				}
			}
			if (!closed) add({ kind: 'error', text: CONNECTION_CUT });
		} finally {
			if (current === controller) {
				current = null;
				state.busy = false;
				release();
			}
		}
	}

	/** A card still waiting for its answer when the request ended: its outcome is not known. */
	function release() {
		const card = sendingCard();
		if (card) settle(card, 'unknown');
	}

	return {
		state,
		canAsk,

		/**
		 * Sends `text` as the next question. Does nothing while a reply is streaming, while a card
		 * waits for its answer or while the consent screen is up.
		 * @returns {Promise<boolean>} whether the question was sent
		 */
		async ask(text) {
			const value = String(text ?? '').trim();
			if (!value || !canAsk()) return false;
			add({ kind: 'user', text: value });
			const body = { text: value };
			if (state.conversationId) body.conversation_id = state.conversationId;
			await run(`${ROOT}/messages`, body, false);
			return true;
		},

		/** Answers the waiting card: `true` records the entry, `false` discards it. */
		async decide(record) {
			const card = openCard();
			if (!card || card.sending || state.busy) return;
			card.sending = true;
			card.deciding = record ? 'record' : 'discard';
			await run(`${ROOT}/proposals/${encodeURIComponent(card.proposalId)}/${record ? 'record' : 'discard'}`, undefined, true);
		},

		/**
		 * Stops reading the stream. The server finishes the turn; the conversation goes on.
		 * A card whose answer was under way is settled as unknown.
		 */
		stop() {
			if (!current) return;
			current.abort();
			current = null;
			state.busy = false;
			release();
		},

		/** Closes the conversation on the server (a failure is ignored) and clears the state. */
		async reset() {
			const id = state.conversationId;
			current?.abort();
			current = null;
			state.items = [];
			state.busy = false;
			state.conversationId = null;
			if (!id) return;
			try {
				await request(`${ROOT}/conversations/${encodeURIComponent(id)}/close`, { method: 'POST' });
			} catch {
				// The server expires the conversation anyway.
			}
		},

		/** The consent screen was agreed to: questions are accepted again. */
		consentGiven() {
			state.consentNeeded = false;
		},

		/** Ties the state to the account `owner`; another account's conversation is dropped. */
		adopt(owner) {
			if (state.owner === owner) return;
			current?.abort();
			current = null;
			state.items = [];
			state.busy = false;
			state.conversationId = null;
			state.consentNeeded = false;
			state.returned = null;
			state.owner = owner;
		}
	};
}
