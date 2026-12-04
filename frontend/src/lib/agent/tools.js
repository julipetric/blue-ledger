// Executes the agent's tool calls against a book adapter. Every input is validated here
// before the book is touched, because the model's output is untrusted. The only path to a
// journal write is `propose_transaction`, and it records only after the person confirms.
//
// The book adapter is injected: `{context(), view(name), transactions({limit, before, account}),
// query(bql), preview(draft) -> {errors, entry}, record(entry)}`, all async.

/** Upper bound, in characters, of the `content` of a tool result. */
export const MAX_RESULT_CHARS = 40000;

/** Tool names the executor accepts; they match `agent/tools.json`. */
export const TOOL_NAMES = [
	'get_book_context',
	'get_view',
	'list_transactions',
	'run_query',
	'propose_transaction',
];

/** Values of the `view` input of `get_view`; they match `agent/tools.json`. */
export const VIEWS = ['allocation', 'drift', 'goals', 'targets', 'holdings', 'totals'];

const MIN_LIMIT = 1;
const MAX_LIMIT = 100;

/** Raised for input that does not satisfy a tool's schema; its message is shown to the model. */
class InvalidInput extends Error {}

const isObject = (v) => typeof v === 'object' && v !== null && !Array.isArray(v);
const isNonEmptyString = (v) => typeof v === 'string' && v.trim() !== '';

/** Throws unless `input` is an object with exactly the keys `keys`. */
function exactKeys(input, keys) {
	if (!isObject(input)) throw new InvalidInput('The input must be an object.');
	for (const k of keys) {
		if (!(k in input)) throw new InvalidInput(`Missing property: ${k}.`);
	}
	for (const k of Object.keys(input)) {
		if (!keys.includes(k)) throw new InvalidInput(`Unexpected property: ${k}.`);
	}
}

function requireText(input, key) {
	if (!isNonEmptyString(input[key])) throw new InvalidInput(`${key} must be a non-empty string.`);
	return input[key];
}

/** Validators return the normalised input; they never touch the book. */
const VALIDATORS = {
	get_book_context(input) {
		exactKeys(input, []);
		return {};
	},
	get_view(input) {
		exactKeys(input, ['view']);
		if (!VIEWS.includes(input.view)) throw new InvalidInput(`view must be one of: ${VIEWS.join(', ')}.`);
		return { view: input.view };
	},
	list_transactions(input) {
		exactKeys(input, ['account', 'before', 'limit']);
		const { account, before, limit } = input;
		if (account !== null && typeof account !== 'string') throw new InvalidInput('account must be a string or null.');
		if (before !== null && !Number.isInteger(before)) throw new InvalidInput('before must be an integer or null.');
		if (!Number.isInteger(limit)) throw new InvalidInput('limit must be an integer.');
		return { account, before, limit: Math.min(MAX_LIMIT, Math.max(MIN_LIMIT, limit)) };
	},
	run_query(input) {
		exactKeys(input, ['bql']);
		return { bql: requireText(input, 'bql') };
	},
	propose_transaction(input) {
		exactKeys(input, ['draft', 'summary']);
		return { draft: requireText(input, 'draft'), summary: requireText(input, 'summary') };
	},
};

const HANDLERS = {
	get_book_context: (_input, { book }) => book.context(),
	async get_view({ view }, { book }) {
		if (view !== 'totals') return book.view(view);
		const { summary, lens_totals } = await book.view('snapshot');
		return { summary, lens_totals };
	},
	list_transactions: (input, { book }) => book.transactions(input),
	run_query: ({ bql }, { book }) => book.query(bql),
	async propose_transaction({ draft, summary }, { book, confirm }) {
		// Without a way to ask the person nothing may be recorded, so the gate runs first.
		if (typeof confirm !== 'function') throw new Error('No confirmation is available; nothing was recorded.');
		const { errors, entry } = (await book.preview(draft)) ?? {};
		if (!Array.isArray(errors)) throw new Error('The validation gate gave no verdict; nothing was recorded.');
		if (errors.length) throw Object.assign(new Error(errors.join('; ')), { errors });
		if (typeof entry !== 'string' || entry.trim() === '') {
			throw new Error('The validation gate returned no entry; nothing was recorded.');
		}
		// The text on the card is the text recorded: `record` receives the previewed entry.
		// Only an explicit `true` is a yes; any other answer declines.
		const answer = await confirm({ entry, summary });
		if (answer !== true) return { status: 'declined' };
		await book.record(entry);
		return { status: 'recorded', entry };
	},
};

/**
 * Serialises a tool result as JSON text of at most `MAX_RESULT_CHARS`. A longer result is
 * replaced by a JSON object holding a prefix of its text and `"truncated": true`, so the
 * model sees that the data is incomplete. A `status` string of the result survives the cut:
 * it says whether an entry was recorded.
 * @param {unknown} value
 * @returns {string}
 */
function serialise(value) {
	const text = JSON.stringify(value) ?? 'null';
	if (text.length <= MAX_RESULT_CHARS) return text;
	const status = typeof value?.status === 'string' ? { status: value.status.slice(0, 100) } : {};
	let keep = MAX_RESULT_CHARS;
	// JSON escaping can lengthen the prefix, so shrink until the wrapper fits.
	for (;;) {
		const wrapped = JSON.stringify({ truncated: true, ...status, text: text.slice(0, keep) });
		if (wrapped.length <= MAX_RESULT_CHARS) return wrapped;
		keep -= Math.max(1, wrapped.length - MAX_RESULT_CHARS);
	}
}

const failure = (message) => ({ content: serialise({ error: message }), isError: true });

/**
 * Runs one tool call.
 *
 * A call that fails validation or whose book operation throws yields `isError: true` with
 * the readable message; an error named `SessionChanged` propagates, since the caller tears
 * the session down.
 * @param {{name: string, input: unknown}} call
 * @param {{book: object, confirm?: (card: {entry: string, summary: string}) => Promise<boolean>}} deps
 *   `confirm` shows the person the entry and resolves true only on their click.
 * @returns {Promise<{content: string, isError: boolean}>}
 */
export async function runTool({ name, input }, deps) {
	if (!TOOL_NAMES.includes(name)) return failure(`Unknown tool: ${String(name)}.`);
	try {
		const valid = VALIDATORS[name](input);
		const result = await HANDLERS[name](valid, deps);
		return { content: serialise(result), isError: false };
	} catch (e) {
		if (e?.name === 'SessionChanged') throw e;
		return failure((Array.isArray(e?.errors) && e.errors.join('; ')) || e?.message || 'The tool failed.');
	}
}
