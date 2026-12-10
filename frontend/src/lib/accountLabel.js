// Reads a ledger account path as the person would name it: a holding at a broker, cash at a
// broker, contributions, dividends. Pure functions; the wording lives in the `labels` messages.
//
// Account shapes:
//   Assets:Broker:<Broker>:<Instrument>        a holding
//   Assets:Broker:<Broker>:Cash:<CCY>          cash at a broker
//   Assets:Broker:<Broker>:FixedTerm:<CCY>     a term deposit at a broker
//   Equity:Funding:<Broker>                    money contributed to or withdrawn from a broker
//   Income:Capital-Gains                       realized result of sales
//   Income:Dividends[:...]                     dividends and coupons
//   Income:Contributions                       counterpart of a contribution
//   Income:Yield                               interest and yield
//   Expenses:Commissions                       fees; any other Expenses:* is an expense

/**
 * @typedef {'holding'|'cash'|'termDeposit'|'funding'|'gains'|'dividends'|'contributions'|'yield'|'fees'|'expense'|'other'} AccountKind
 */

const segments = (path) => String(path ?? '').split(':').filter(Boolean);

/**
 * Structured reading of an account path.
 * @param {string} path
 * @returns {{ kind: AccountKind, broker: string | null, instrument: string | null, currency: string | null }}
 */
export function accountParts(path) {
	const s = segments(path);
	const none = { kind: /** @type {AccountKind} */ ('other'), broker: null, instrument: null, currency: null };
	if (s[0] === 'Assets' && s[1] === 'Broker' && s.length >= 3) {
		const broker = s[2];
		if (s.length === 4) return { ...none, kind: 'holding', broker, instrument: s[3] };
		if (s.length === 5 && s[3] === 'Cash') return { ...none, kind: 'cash', broker, currency: s[4] };
		if (s.length === 5 && s[3] === 'FixedTerm') return { ...none, kind: 'termDeposit', broker, currency: s[4] };
		return { ...none, broker };
	}
	if (s[0] === 'Equity' && s[1] === 'Funding' && s.length === 3) return { ...none, kind: 'funding', broker: s[2] };
	if (s[0] === 'Income') {
		if (s[1] === 'Capital-Gains') return { ...none, kind: 'gains' };
		if (s[1] === 'Dividends') return { ...none, kind: 'dividends' };
		if (s[1] === 'Contributions') return { ...none, kind: 'contributions' };
		if (s[1] === 'Yield') return { ...none, kind: 'yield' };
	}
	if (s[0] === 'Expenses' && s.length >= 2) return { ...none, kind: s[1] === 'Commissions' ? 'fees' : 'expense' };
	return none;
}

/** The last two path segments with separators turned into spaces: `Capital Gains`. */
function humanize(path) {
	const s = segments(path);
	return s
		.slice(-2)
		.map((x) => x.replace(/[-_]+/g, ' '))
		.join(' · ');
}

const KEYS = {
	holding: 'labels.holding',
	cash: 'labels.cash',
	termDeposit: 'labels.termDeposit',
	funding: 'labels.funding',
	gains: 'labels.gains',
	dividends: 'labels.dividends',
	contributions: 'labels.contributions',
	yield: 'labels.yield',
	fees: 'labels.fees',
	expense: 'labels.expense'
};

/**
 * Message key and parameters naming an account.
 * @param {string} path
 * @returns {{ key: string, params: Record<string, string> }}
 */
export function describeAccount(path) {
	const p = accountParts(path);
	const key = KEYS[p.kind];
	if (!key) return { key: 'labels.other', params: { name: humanize(path) } };
	if (p.kind === 'expense') return { key, params: { name: humanize(path) } };
	return {
		key,
		params: Object.fromEntries(
			Object.entries({ broker: p.broker, instrument: p.instrument, currency: p.currency }).filter(([, v]) => v !== null)
		)
	};
}

/**
 * The brokers that have asset accounts among the paths, sorted. A broker with only a funding
 * account is left out: the broker filter selects transactions by asset account.
 * @param {Iterable<string>} paths
 * @returns {string[]}
 */
export function brokersOf(paths) {
	const found = new Set();
	for (const path of paths) {
		const { kind, broker } = accountParts(path);
		if (broker && kind !== 'funding') found.add(broker);
	}
	return [...found].sort((a, b) => a.localeCompare(b));
}

/** The account prefix that selects every account of a broker's holdings and cash. */
export const brokerPrefix = (broker) => `Assets:Broker:${broker}`;
