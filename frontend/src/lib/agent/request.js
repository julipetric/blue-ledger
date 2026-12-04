// The Messages API transport of the assistant: the request a conversation sends, the client
// that sends it and the wording of what can go wrong. The modules here are plain functions so
// the conversation can be tested without a network.

import Anthropic from '@anthropic-ai/sdk';

/** Output cap of one reply; the demo proxy enforces the same value on its side. */
export const MAX_TOKENS = 8000;

const FALLBACK_BETA = 'server-side-fallback-2026-07-01';

/** Models that take server-side refusal fallbacks; the smaller model has none. */
const FALLBACK_MODELS = new Set(['claude-opus-5-5', 'claude-sonnet-5-5']);

/**
 * The body of one streaming request. These models always think, so no `thinking` parameter is
 * sent; they reject forced tool choice and sampling parameters, so none are sent either; the
 * depth of reasoning is set through `output_config.effort`. The fallback beta rides along only
 * for the models that support it. `system` and `tools` are optional: an absent one is not sent
 * (the demo proxy supplies both itself).
 * @param {{model: string, system?: string, tools?: object[], messages: object[]}} input
 */
export function buildParams({ model, system, tools, messages }) {
	const params = {
		model,
		max_tokens: MAX_TOKENS,
		messages,
		output_config: { effort: 'medium' },
	};
	if (system !== undefined) params.system = system;
	if (tools !== undefined) params.tools = tools;
	if (FALLBACK_MODELS.has(model)) {
		params.betas = [FALLBACK_BETA];
		params.fallbacks = 'default';
	}
	return params;
}

/**
 * A client for the demo proxy, which holds the real credential. The key below is a placeholder
 * the SDK needs to build its headers; the proxy ignores it. Retries are off because every
 * attempt the proxy accepts is billed and counted against the visitor's limits.
 * @param {string} origin the site's origin
 */
export function demoClient(origin) {
	return new Anthropic({
		baseURL: `${origin}/api/chat`,
		apiKey: 'demo',
		maxRetries: 0,
		dangerouslyAllowBrowser: true,
	});
}

/**
 * Builds the `send` function a conversation expects. One call streams one request over the
 * given history, hands each text delta to `onText` and resolves the final message's `content`
 * and `stop_reason`. `signal` aborts the request.
 * @param {{beta: {messages: {stream: Function}}}} client
 * @param {{model: string, system?: string, tools?: object[]}} setup
 */
export function sender(client, { model, system, tools }) {
	return async function send(messages, { signal, onText } = {}) {
		const stream = client.beta.messages.stream(buildParams({ model, system, tools, messages }), { signal });
		// A delta that arrives after the abort belongs to a request nobody is waiting for.
		if (onText) stream.on('text', (delta) => signal?.aborted || onText(delta));
		const message = await stream.finalMessage();
		return { content: message.content, stop_reason: message.stop_reason };
	};
}

export const LIMIT_MESSAGE = 'The demo assistant reached its limit. Try again later.';

/**
 * A short line for the person about a failed request. It is built from the HTTP status alone:
 * response bodies and credentials never reach the screen.
 * @param {unknown} error
 * @returns {string}
 */
export function describeError(error) {
	const status = /** @type {any} */ (error)?.status;
	if (status === 429) return LIMIT_MESSAGE;
	if (status === 413 || status === 422) return 'This conversation is too long for the demo. Start a new chat.';
	if (status === 503) return 'The assistant is not available right now.';
	if (typeof status !== 'number' && (error instanceof TypeError || /connection|fetch|network/i.test(/** @type {any} */ (error)?.message ?? ''))) {
		return 'The assistant could not be reached. Check your connection and try again.';
	}
	return 'The assistant could not answer. Try again in a moment.';
}
