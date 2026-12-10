// Pure view logic for the journal's posting tables: grouping of per-lot postings and the
// realized gain/loss reading of capital-gains postings.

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
