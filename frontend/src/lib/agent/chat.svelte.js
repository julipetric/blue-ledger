/**
 * The assistant's conversation as the Assistant page shows it.
 *
 * `chat` is the reactive state: the transcript (`items`), whether a question is being
 * answered (`busy`), the confirm card waiting for the person (`pending`) and whether the
 * assistant can be used at all (`available`, with `reason` saying why not: 'loading',
 * 'disabled' or 'own-book').
 *
 * One conversation exists at a time and it works on the demo portfolio only: its book is a
 * private copy of the demo, and its requests go through the demo proxy of this site. While a
 * guest or account portfolio is open the assistant is unavailable, so an own book never goes
 * through the proxy. The conversation is dropped, after aborting what it was doing, whenever
 * the open portfolio changes identity (demo, guest, account, another user) and whenever the
 * vault is wiped.
 *
 * Each conversation has a generation number. Callbacks that outlive their conversation (streamed
 * text, tool activity, a card, a result that arrives after an abort) compare it with the current
 * one and do nothing when it has moved on, so a dropped conversation never touches the screen.
 */

import { untrack } from 'svelte';
import { auth } from '../auth.svelte.js';
import { settingsState, savedDocument } from '../settings.svelte.js';
import { vault, vaultCall, onWipe } from '../vault.svelte.js';
import { createConversation } from './loop.js';
import { demoBook } from './books.js';
import { demoClient, sender, describeError } from './request.js';

/** The model id the demo path names; the proxy decides the model that actually answers. */
const DEMO_MODEL = 'claude-opus-5-5';

export const MESSAGES = {
	disabled: 'The assistant is not enabled on this site.',
	ownBook:
		'The assistant works on the demo portfolio for now. Your own portfolio needs your own Claude API key, which comes in a later version.',
};

const STATUS_NOTES = {
	refused: 'The assistant declined to answer that.',
	truncated: 'The reply was cut short. Try asking in a different way.',
	limit: 'The assistant used its step limit on this question. Ask again to continue.',
};

const KEPT_NOTE = 'Entries recorded during that question stay in this chat’s copy of the book.';

/**
 * `items` entries: `{id, kind: 'user' | 'assistant' | 'activity' | 'recorded' | 'note' | 'error', text}`;
 * a `recorded` entry carries the booked text in `text`.
 */
export const chat = $state({
	items: /** @type {{id: number, kind: string, text: string}[]} */ ([]),
	busy: false,
	pending: /** @type {{entry: string, summary: string} | null} */ (null),
	available: false,
	reason: /** @type {'loading' | 'disabled' | 'own-book' | null} */ ('loading'),
});

const ACTIVITY = {
	get_book_context: 'Reading the book context',
	get_view: 'Reading a view',
	list_transactions: 'Listing transactions',
	run_query: 'Running a query',
	propose_transaction: 'Checking a draft entry',
};

let generation = 0;
let nextId = 1;
/** @type {ReturnType<typeof createConversation> | null} */
let conversation = null;
/** @type {AbortController | null} */
let controller = null;
/** @type {((answer: boolean) => void) | null} */
let settleCard = null;
/** The open portfolio's identity when the current conversation began, or null before one did. */
let identity = null;
/** Entries recorded by the question being answered. */
let recorded = 0;

function add(kind, text) {
	chat.items.push({ id: nextId++, kind, text });
	// The reactive proxy of the new entry, so streamed text can be appended to it.
	return chat.items[chat.items.length - 1];
}

/** Closes the confirm card, if any, with `answer`. */
function closeCard(answer) {
	const settle = settleCard;
	settleCard = null;
	chat.pending = null;
	settle?.(answer);
}

/** The settings document the demo pages show: the saved one, unless the pages could not apply it. */
function demoDocument() {
	const { status } = settingsState;
	return status === 'rejected' || status === 'unreachable' ? null : savedDocument();
}

/** Builds the conversation of generation `gen`. */
function start(gen) {
	const live = () => gen === generation;
	/** The assistant entry that streamed text is appended to; a tool call ends it. */
	let streaming = null;
	const inner = demoBook(vaultCall, demoDocument);
	const book = {
		...inner,
		async record(entry) {
			await inner.record(entry);
			if (live()) {
				recorded += 1;
				add('recorded', entry);
			}
		},
	};
	// The demo proxy owns the system prompt and the tool definitions, so the request carries the
	// messages only.
	const send = sender(demoClient(window.location.origin), { model: DEMO_MODEL, system: undefined, tools: undefined });
	return createConversation({
		send,
		book,
		confirm: (card) =>
			new Promise((resolve) => {
				if (!live()) return resolve(false);
				settleCard = resolve;
				chat.pending = card;
			}),
		onText(delta) {
			if (!live() || !delta) return;
			if (!streaming) streaming = add('assistant', '');
			streaming.text += delta;
		},
		onActivity({ name }) {
			if (!live()) return;
			streaming = null;
			add('activity', ACTIVITY[name] ?? 'Working');
		},
	});
}

/**
 * Sends `text` as the next question. Does nothing while a question is being answered, while a
 * card waits or while the assistant is unavailable.
 * @param {string} text
 */
export async function ask(text) {
	const question = String(text ?? '').trim();
	if (!question || chat.busy || chat.pending || !chat.available) return;
	const gen = generation;
	identity ??= currentIdentity();
	conversation ??= start(gen);
	const mine = new AbortController();
	controller = mine;
	recorded = 0;
	chat.busy = true;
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
			chat.busy = false;
			controller = null;
		}
	}
}

/** Answers the confirm card: `true` records the entry shown, `false` discards it. */
export function decide(yes) {
	if (!chat.pending) return;
	if (yes !== true) add('note', 'Entry discarded.');
	closeCard(yes === true);
}

/** Aborts the question being answered; a waiting card is closed as a "no". The transcript stays. */
export function stop() {
	controller?.abort();
	closeCard(false);
}

/** Aborts whatever is running and drops the conversation, its book copy and the transcript. */
export function reset() {
	stop();
	generation += 1;
	conversation = null;
	controller = null;
	identity = null;
	recorded = 0;
	chat.items = [];
	chat.busy = false;
}

/** Which portfolio is open: 'demo' when none, else its kind and owner. */
function currentIdentity() {
	return vault.open ? `${vault.mode}:${vault.email ?? ''}:${auth.session?.user?.id ?? ''}` : 'demo';
}

onWipe(reset);

// Availability and identity follow the vault and the site's configuration.
$effect.root(() => {
	$effect(() => {
		const key = currentIdentity();
		const ready = vault.ready && auth.ready;
		const own = vault.open;
		const demo = auth.chatDemo;
		untrack(() => {
			if (identity !== null && identity !== key) reset();
			if (!ready) {
				chat.available = false;
				chat.reason = 'loading';
			} else if (own) {
				chat.available = false;
				chat.reason = 'own-book';
			} else if (!demo) {
				chat.available = false;
				chat.reason = 'disabled';
			} else {
				chat.available = true;
				chat.reason = null;
			}
		});
	});
});
