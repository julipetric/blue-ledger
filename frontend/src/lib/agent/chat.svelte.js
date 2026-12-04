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
 * The state machine itself (transcript, card, guards against late events) is session.js; this
 * module binds it to the reactive state, the demo transport and the vault.
 */

import { untrack } from 'svelte';
import { auth } from '../auth.svelte.js';
import { settingsState, savedDocument } from '../settings.svelte.js';
import { vault, vaultCall, onWipe } from '../vault.svelte.js';
import { createConversation } from './loop.js';
import { createSession } from './session.js';
import { demoBook } from './books.js';
import { demoClient, sender, describeError } from './request.js';

/** The model id the demo path names; the proxy decides the model that actually answers. */
const DEMO_MODEL = 'claude-opus-5-5';

export const MESSAGES = {
	disabled: 'The assistant is not enabled on this site.',
	ownBook:
		'The assistant works on the demo portfolio for now. Your own portfolio needs your own Claude API key, which comes in a later version.',
};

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

/** The settings document the demo pages show: the saved one, unless the pages could not apply it. */
function demoDocument() {
	const { status } = settingsState;
	return status === 'rejected' || status === 'unreachable' ? null : savedDocument();
}

const session = createSession({
	state: chat,
	describeError,
	start({ onText, onActivity, confirm, onRecorded }) {
		const inner = demoBook(vaultCall, demoDocument);
		const book = {
			...inner,
			async record(entry) {
				await inner.record(entry);
				onRecorded(entry);
			},
		};
		// The demo proxy owns the system prompt and the tool definitions, so the request carries the
		// messages only.
		const send = sender(demoClient(window.location.origin), { model: DEMO_MODEL });
		return createConversation({ send, book, confirm, onText, onActivity });
	},
});

/**
 * Sends `text` as the next question. Does nothing while a question is being answered, while a
 * card waits or while the assistant is unavailable.
 * @param {string} text
 */
export const ask = (text) => session.ask(text);

/** Answers the confirm card: `true` records the entry shown, `false` discards it. */
export const decide = (yes) => session.decide(yes);

/** Aborts the question being answered; a waiting card is closed as a "no". The transcript stays. */
export const stop = () => session.stop();

/** Aborts whatever is running and drops the conversation, its book copy and the transcript. */
export const reset = () => session.reset();

/** Which portfolio is open: 'demo' when none, else its kind and owner. */
function currentIdentity() {
	return vault.open ? `${vault.mode}:${vault.email ?? ''}:${auth.session?.user?.id ?? ''}` : 'demo';
}

onWipe(() => session.reset());

// Availability and identity follow the vault and the site's configuration.
$effect.root(() => {
	$effect(() => {
		const snapshot = {
			key: currentIdentity(),
			ready: vault.ready && auth.ready,
			own: vault.open,
			enabled: auth.chatDemo,
		};
		untrack(() => session.sync(snapshot));
	});
});
