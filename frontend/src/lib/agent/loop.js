// One conversation with the model: the Messages API history, the request loop and the tool
// round trips. Every collaborator is injected (`send`, `book`, `confirm`, `onText`,
// `onActivity`), so the loop runs the same against the real API and against a scripted fake.
//
// The history is append-only while a question succeeds: assistant `content` is stored exactly
// as received, so thinking blocks and their signatures go back to the API untouched. A
// question that does not finish (refusal, error, abort) is removed whole, so the history
// always alternates roles and every `tool_use` has its `tool_result`. Entries that a tool
// already recorded in the book stay recorded.

import { runTool } from './tools.js';

/** Upper bound of model requests spent on one question. */
export const MAX_STEPS = 8;

const LIMIT_MESSAGE = 'Step limit reached; ask the person how to continue.';

const abortError = () => new DOMException('The operation was aborted.', 'AbortError');

const textBlock = (text) => ({ type: 'text', text });

const toolUses = (content) => content.filter((b) => b?.type === 'tool_use');

function toolResult(id, { content, isError }) {
	const block = { type: 'tool_result', tool_use_id: id, content };
	if (isError) block.is_error = true;
	return block;
}

/**
 * Builds a conversation.
 *
 * `send(messages, {signal, onText})` performs one streaming request over the history and
 * resolves `{content, stop_reason}`. `book` is the adapter `runTool` expects. `confirm` shows
 * the person a card and resolves true only on their click. `onText` receives streamed text;
 * `onActivity({name, input})` is called once per tool call, before the tool runs.
 * @param {{send: Function, book: object, confirm: Function, onText?: Function, onActivity?: Function}} deps
 * @returns {{
 *   ask: (text: string, opts?: {signal?: AbortSignal}) => Promise<{status: 'done'|'refused'|'truncated'|'limit'}>,
 *   messages: () => object[],
 * }}
 */
export function createConversation({ send, book, confirm, onText, onActivity }) {
	/** @type {{role: 'user'|'assistant', content: any}[]} */
	const history = [];
	let running = false;

	/**
	 * Adds the question to the history and returns the function that restores the exact prior
	 * state. A question that follows a user message (the step limit leaves one) joins it, which
	 * keeps the roles alternating; the earlier message object is replaced, never edited, so the
	 * restore puts back the same object.
	 */
	function open(text) {
		const length = history.length;
		const last = history[length - 1];
		if (last?.role === 'user') {
			const blocks = typeof last.content === 'string' ? [textBlock(last.content)] : last.content;
			history[length - 1] = { role: 'user', content: [...blocks, textBlock(text)] };
		} else {
			history.push({ role: 'user', content: [textBlock(text)] });
		}
		return () => {
			history.length = length;
			if (last) history[length - 1] = last;
		};
	}

	/** Runs every tool of one assistant turn in order and returns the `tool_result` blocks. */
	async function runTools(uses, signal) {
		const guardedBook = {
			context: (...a) => book.context(...a),
			view: (...a) => book.view(...a),
			transactions: (...a) => book.transactions(...a),
			query: (...a) => book.query(...a),
			preview: (...a) => book.preview(...a),
			// Nothing is written once the signal has aborted, whatever the card answered.
			record: async (...a) => {
				if (signal?.aborted) throw abortError();
				return book.record(...a);
			},
		};
		const guardedConfirm = async (card) => {
			const answer = await confirm(card);
			return signal?.aborted ? false : answer;
		};
		const results = [];
		for (const use of uses) {
			if (signal?.aborted) throw abortError();
			onActivity?.({ name: use.name, input: use.input });
			const outcome = await runTool(
				{ name: use.name, input: use.input },
				{ book: guardedBook, confirm: guardedConfirm },
			);
			if (signal?.aborted) throw abortError();
			results.push(toolResult(use.id, outcome));
		}
		return results;
	}

	async function turn(signal) {
		for (let step = 1; step <= MAX_STEPS; step++) {
			if (signal?.aborted) throw abortError();
			const response = await send(history.slice(), { signal, onText });
			if (signal?.aborted) throw abortError();
			if (!Array.isArray(response?.content)) throw new Error('The model response has no content.');
			const { content, stop_reason: reason } = response;
			const uses = toolUses(content);

			if (reason === 'refusal') return { status: 'refused', discard: true };
			if (reason === 'max_tokens') {
				if (uses.length) return { status: 'truncated', discard: true };
				history.push({ role: 'assistant', content });
				return { status: 'truncated' };
			}
			if (reason === 'pause_turn') {
				history.push({ role: 'assistant', content });
				continue;
			}
			if (reason === 'tool_use' && uses.length) {
				history.push({ role: 'assistant', content });
				if (step === MAX_STEPS) {
					const pending = uses.map((u) => toolResult(u.id, { content: JSON.stringify({ error: LIMIT_MESSAGE }), isError: true }));
					history.push({ role: 'user', content: pending });
					return { status: 'limit' };
				}
				history.push({ role: 'user', content: await runTools(uses, signal) });
				continue;
			}
			// Tool calls under any other stop reason were not completed by the model; they would
			// leave a `tool_use` without a result, so the question is dropped.
			if (uses.length) return { status: 'truncated', discard: true };
			history.push({ role: 'assistant', content });
			return { status: 'done' };
		}
		// Only `pause_turn` reaches this point: the last request of the budget ended paused, and
		// the assistant message already in the history is a valid last entry.
		return { status: 'limit' };
	}

	return {
		async ask(text, { signal } = {}) {
			if (running) throw new Error('A question is already being answered.');
			if (signal?.aborted) throw abortError();
			running = true;
			const restore = open(text);
			try {
				const { status, discard } = await turn(signal);
				if (discard) restore();
				return { status };
			} catch (e) {
				restore();
				throw e;
			} finally {
				running = false;
			}
		},
		messages: () => structuredClone(history),
	};
}
