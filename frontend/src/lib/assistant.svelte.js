/**
 * The assistant's conversation as the Assistant page shows it.
 *
 * `chat` is the reactive state (see `newState` in assistant.js): the transcript, whether a
 * reply is streaming, the open conversation's id and whether the consent screen has to be
 * shown again. One conversation exists at a time. It lives while the session does, across
 * visits to other pages, and belongs to the account that started it: `adopt` drops it when
 * another account is open, and forgetting the account (sign-out, a change of user) drops it at
 * once. A reload starts a new one.
 *
 * Requests go through the same authenticated transport as the rest of `/api/me`. After an
 * entry is recorded the account is read again, so the book's version is the stored one, and
 * the cached views are dropped; the open page is not re-mounted.
 */

import { onAccountCleared, refresh, stream } from './account.svelte.js';
import { createAssistant, newState } from './assistant.js';
import { invalidateViews } from './revision.svelte.js';

export const chat = $state(newState());

const assistant = createAssistant({
	state: chat,
	request: stream,
	onBookChanged() {
		refresh()
			.catch(() => {})
			.finally(() => invalidateViews());
	}
});

export const { canAsk, ask, decide, stop, reset, consentGiven, adopt } = assistant;

// Nothing of a conversation outlives the account it belonged to, wherever in the app the
// account is forgotten.
onAccountCleared(() => adopt(null));
