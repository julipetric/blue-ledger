// Pure view logic for the journal: the plain-language reading of a transaction, the grouping of
// per-lot postings and the realized gain/loss reading of capital-gains postings.

import { accountParts } from './accountLabel.js';

const DECIMAL = /^([+-])?(\d+)(?:\.(\d+))?$/;

/**
 * Parses a plain decimal string into an integer count of 10^-scale units.
 * @param {unknown} value
 * @returns {{ n: bigint, scale: number } | null} null when the value is not a plain decimal
 */
function parseDecimal(value) {
	const m = DECIMAL.exec(String(value ?? '').trim());
	if (!m) return null;
	const frac = m[3] ?? '';
	const n = BigInt(m[2] + frac);
	return { n: m[1] === '-' ? -n : n, scale: frac.length };
}

/**
 * Exact sum of decimal strings, shown with the largest number of decimals among the addends.
 * @param {unknown[]} values
 * @returns {string | null} null when any value is not a plain decimal or the list is empty
 */
export function sumDecimals(values) {
	if (values.length === 0) return null;
	const parsed = values.map(parseDecimal);
	if (parsed.some((p) => p === null)) return null;
	const scale = Math.max(...parsed.map((p) => p.scale));
	const total = parsed.reduce((acc, p) => acc + p.n * 10n ** BigInt(scale - p.scale), 0n);
	const negative = total < 0n;
	const digits = (negative ? -total : total).toString().padStart(scale + 1, '0');
	const whole = digits.slice(0, digits.length - scale);
	const frac = digits.slice(digits.length - scale);
	return `${negative ? '-' : ''}${whole}${scale > 0 ? `.${frac}` : ''}`;
}

// Postings merge when they hit the same account and commodity, carry a cost, and share the
// cost currency and the price: the lots of one FIFO sale differ only in cost basis and date.
const mergeKey = (p) =>
	p.units == null || p.cost == null || parseDecimal(p.units) === null
		? null
		: JSON.stringify([p.account, p.currency ?? null, p.cost_currency ?? null, p.price ?? null, p.price_currency ?? null]);

/**
 * Rows of a transaction's postings: consecutive postings that share a merge key collapse into
 * one group row when there are two or more; every other posting is a single row.
 * @param {Array<Record<string, any>>} postings
 * @returns {Array<{ kind: 'single', posting: object } | { kind: 'group', account: string, units: string, currency: string | null, price: any, price_currency: any, count: number, lots: object[] }>}
 */
export function groupPostings(postings) {
	const rows = [];
	let i = 0;
	while (i < postings.length) {
		const key = mergeKey(postings[i]);
		let j = i + 1;
		if (key !== null) while (j < postings.length && mergeKey(postings[j]) === key) j++;
		const run = postings.slice(i, j);
		if (run.length >= 2) {
			const first = run[0];
			rows.push({
				kind: 'group',
				account: first.account,
				units: sumDecimals(run.map((p) => p.units)),
				currency: first.currency ?? null,
				price: first.price ?? null,
				price_currency: first.price_currency ?? null,
				count: run.length,
				lots: run
			});
		} else {
			rows.push({ kind: 'single', posting: run[0] });
		}
		i = j;
	}
	return rows;
}

/**
 * Beancount books income with a negative sign, so a negative capital-gains amount is a gain.
 * @param {{ account?: string, units?: unknown }} p
 * @returns {'gain' | 'loss' | null} null for other accounts and for zero or unreadable amounts
 */
export function realizedKind(p) {
	if (!String(p.account ?? '').includes('Income:Capital-Gains')) return null;
	const d = parseDecimal(p.units);
	if (d === null || d.n === 0n) return null;
	return d.n < 0n ? 'gain' : 'loss';
}

const sign = (v) => parseDecimal(v)?.n ?? null;
const isStated = (p) => p.units != null && sign(p.units) !== null;
const abs = (v) => String(v).replace(/^-/, '');
const money = (value, currency) => `${value} ${currency ?? ''}`.trim();

/** Exact product of two plain decimal strings, or null when either is not one. */
function multiplyDecimals(a, b) {
	const x = parseDecimal(a);
	const y = parseDecimal(b);
	if (x === null || y === null) return null;
	const scale = x.scale + y.scale;
	const total = x.n * y.n;
	const digits = (total < 0n ? -total : total).toString().padStart(scale + 1, '0');
	const frac = digits.slice(digits.length - scale);
	return `${total < 0n ? '-' : ''}${digits.slice(0, digits.length - scale)}${scale > 0 ? `.${frac}` : ''}`;
}

/** Unsigned amount of the first leg that states one, as `{value, currency}`. */
const legAmount = (legs) => {
	const leg = legs.find(isStated);
	return leg ? { value: abs(leg.units), currency: leg.currency ?? null } : null;
};

/**
 * Plain-language reading of a transaction from its postings, in the kinds of the engine's
 * `vault.describe`: buy, sell, subscription, redemption, dividend, interest, contribution,
 * withdrawal, fx and transfer; anything else is `other`.
 *
 * `kind` selects the message `journal.headline.<kind>` with `params`; `amount` is the headline
 * amount as text (null when the postings state none); `realized` is the result of a sale.
 * @param {Array<Record<string, any>>} postings
 * @returns {{ kind: string, params: Record<string, string>, amount: string | null, realized: { kind: 'gain' | 'loss', amount: string } | null }}
 */
export function describeTransaction(postings) {
	const rows = postings.map((p) => ({ p, ...accountParts(p.account) }));
	const of = (...kinds) => rows.filter((r) => kinds.includes(r.kind)).map((r) => r.p);
	const only = (allowed) => rows.every((r) => allowed.includes(r.kind));
	const outcome = (kind, params = {}, amount = null, realized = null) => ({ kind, params, amount, realized });
	const other = outcome('other');

	const brokers = new Set(rows.map((r) => r.broker).filter(Boolean));
	if (brokers.size !== 1) return other;
	const [broker] = brokers;

	const lots = rows.filter((r) => r.kind === 'holding' && r.p.units != null);
	const funding = of('funding');
	const cash = of('cash', 'termDeposit');
	const gains = of('gains');
	const legs = [...funding, ...cash];

	if (lots.length > 0) {
		const instrument = lots[0].instrument;
		if (!only(['holding', 'funding', 'cash', 'fees', 'gains']) || lots.some((r) => r.instrument !== instrument)) return other;
		const units = sumDecimals(lots.map((r) => r.p.units));
		if (units === null) return other;
		const n = sign(units);
		const first = lots[0].p;
		const params = { units: abs(units), instrument, broker };
		const onFunding = funding.length > 0 && cash.length === 0;
		if (n < 0n && gains.length > 0) {
			const proceeds = legAmount(legs.filter((p) => sign(p.units) > 0n));
			const quoted = first.price != null ? multiplyDecimals(abs(units), first.price) : null;
			const amount = proceeds ? money(proceeds.value, proceeds.currency) : quoted ? money(quoted, first.price_currency) : null;
			const g = gains.find((p) => realizedKind(p));
			const realized = g ? { kind: /** @type {'gain' | 'loss'} */ (realizedKind(g)), amount: money(abs(g.units), g.currency) } : null;
			return outcome(onFunding ? 'sell' : 'redemption', params, amount, realized);
		}
		if (n > 0n && gains.length === 0) {
			const paid = legAmount(legs.filter((p) => sign(p.units) < 0n));
			const cost = first.cost != null ? multiplyDecimals(abs(units), first.cost) : null;
			const amount = paid ? money(paid.value, paid.currency) : cost ? money(cost, first.cost_currency) : null;
			return outcome(onFunding || legs.length === 0 ? 'buy' : 'subscription', params, amount);
		}
		return other;
	}

	const received = (kind, account) => {
		if (of(account).length === 0 || !only([account, 'cash', 'termDeposit'])) return null;
		const got = legAmount(cash.filter((p) => sign(p.units) > 0n));
		return outcome(kind, { broker }, got ? money(got.value, got.currency) : null);
	};
	const income = received('dividend', 'dividends') ?? received('interest', 'yield');
	if (income) return income;

	if (funding.length === 1 && of('contributions').length === 1 && only(['funding', 'contributions'])) {
		const f = funding[0];
		const amount = isStated(f) ? money(abs(f.units), f.currency) : null;
		return outcome(isStated(f) && sign(f.units) < 0n ? 'withdrawal' : 'contribution', { broker }, amount);
	}

	if (only(['cash', 'termDeposit']) && cash.length >= 2 && cash.every(isStated)) {
		const out = cash.find((p) => sign(p.units) < 0n);
		const into = cash.find((p) => sign(p.units) > 0n);
		if (new Set(cash.map((p) => p.currency)).size > 1) {
			const amount = out && into ? `${money(abs(out.units), out.currency)} → ${money(into.units, into.currency)}` : null;
			return outcome('fx', { broker }, amount);
		}
		return outcome('transfer', { broker }, into ? money(into.units, into.currency) : null);
	}
	return other;
}
