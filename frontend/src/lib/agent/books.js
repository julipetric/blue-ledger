// Book adapters: the object `runTool` reads and writes through, `{context(), view(name),
// transactions({account, before, limit}), query(bql), preview(draft) -> {errors, entry},
// record(entry)}`, all asynchronous. An engine rejection reaches the caller as an error that
// carries `errors`, which the tool executor shows to the model.

/** The view `name` of `views`; a name the engine does not compute is an error naming it. */
function pick(views, name) {
	if (!views || !Object.hasOwn(views, name)) throw new Error(`Unknown view: ${String(name)}.`);
	return views[name];
}

/**
 * The demo portfolio as a private copy. The engine takes the journal text with every call, so
 * the copy is one string: seeded once on first use, extended by each recorded entry and shared
 * with nobody. A second `demoBook` starts from the seed again.
 *
 * `call(name, args)` runs an engine function. `document` is the settings document the demo
 * pages use (null for the default), or a function returning it, which is read on every use so
 * the answers follow the settings the pages show.
 * @param {(name: string, args: object) => Promise<any>} call
 * @param {object | null | (() => object | null)} document
 */
export function demoBook(call, document) {
	/** @type {Promise<string> | null} */
	let seeded = null;
	/** @type {{journal: string, doc: string, views: Promise<any>} | null} */
	let computed = null;
	const settings = () => (typeof document === 'function' ? document() : document) ?? null;

	// Every call reads the text through `text()`, so a book that is still being seeded is seeded
	// once however many calls arrive together.
	// A seed that fails is forgotten, so the next call tries again.
	const text = () => {
		if (!seeded) {
			const attempt = call('seed', { kind: 'demo' });
			seeded = attempt;
			attempt.catch(() => {
				if (seeded === attempt) seeded = null;
			});
		}
		return seeded;
	};

	async function views() {
		const journal = await text();
		const doc = settings();
		const key = JSON.stringify(doc);
		if (computed?.journal === journal && computed.doc === key) return computed.views;
		const promise = call('views', { journal, document: doc });
		const entry = { journal, doc: key, views: promise };
		computed = entry;
		promise.catch(() => {
			if (computed === entry) computed = null;
		});
		return promise;
	}

	return {
		async context() {
			return call('context', { journal: await text() });
		},
		async view(name) {
			return pick(await views(), name);
		},
		async transactions({ account = null, before = null, limit } = {}) {
			return call('transactions', { journal: await text(), account, before, limit });
		},
		async query(bql) {
			return call('query', { journal: await text(), bql });
		},
		async preview(draft) {
			return call('preview', { journal: await text(), draft });
		},
		async record(entry) {
			const journal = await text();
			const next = await call('append', { journal, draft: entry });
			seeded = Promise.resolve(next);
		},
	};
}

/**
 * The open portfolio (a guest's or an account's) through the vault's own functions. `record`
 * is `recordDraft`, which validates the entry against the book as it stands at the moment of
 * the call and throws when another session changed the book in between.
 * @param {{
 *   recompute: () => Promise<Record<string, any>>,
 *   listTransactions: (args: object) => Promise<any>,
 *   recordDraft: (draft: string) => Promise<void>,
 *   preview: (draft: string) => Promise<{errors: string[], entry: string}>,
 *   query: (bql: string) => Promise<any>,
 *   context: () => Promise<any>,
 * }} api
 */
export function openBook(api) {
	return {
		context: () => api.context(),
		async view(name) {
			return pick(await api.recompute(), name);
		},
		transactions: ({ account = null, before = null, limit } = {}) => api.listTransactions({ account, before, limit }),
		query: (bql) => api.query(bql),
		preview: (draft) => api.preview(draft),
		record: (entry) => api.recordDraft(entry),
	};
}
