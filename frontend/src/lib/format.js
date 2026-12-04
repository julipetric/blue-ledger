/**
 * Number, date and label formatting shared by the views.
 *
 * Money is written with the symbol of the lens it is valued in (`lensMeta.symbol` from
 * /api/display). Ledger columns whose currency is in the header use `amount()`, which writes
 * negatives in parentheses.
 */

const MISSING = '—';

function grouped(v, digits) {
	return Math.abs(Number(v)).toLocaleString('en-US', {
		minimumFractionDigits: digits,
		maximumFractionDigits: digits
	});
}

/** The lens entry for an id in a display payload, or undefined when it is not configured. */
export function lensOf(display, id) {
	return display?.lenses?.find((l) => l.id === id);
}

/** The planning lens entry: the lens the plan, goals and rules are measured in. */
export function planningLens(display) {
	return lensOf(display, display?.planning) ?? display?.lenses?.[0];
}

/** Amount with the lens symbol, e.g. "$1,234" or "€1,234"; negatives as "-$1,234". */
export function money(v, lensMeta, digits = 0) {
	if (v == null) return MISSING;
	return (v < 0 ? '-' : '') + (lensMeta?.symbol ?? '') + grouped(v, digits);
}

/** Amount with an explicit sign, e.g. "+$3,973". */
export function signedMoney(v, lensMeta, digits = 0) {
	if (v == null) return MISSING;
	return (v >= 0 ? '+' : '-') + (lensMeta?.symbol ?? '') + grouped(v, digits);
}

/** Bare amount for a column with its currency in the header; negatives in parentheses. */
export function amount(v, digits = 0) {
	if (v == null) return MISSING;
	const s = grouped(v, digits);
	return v < 0 ? `(${s})` : s;
}

/** Percentage with a fixed number of decimals, e.g. "12.3%". */
export function pct(v, digits = 1) {
	if (v == null) return MISSING;
	return Number(v).toFixed(digits) + '%';
}

/** Percentage with an explicit sign, e.g. "+1.5%". */
export function signedPct(v, digits = 1) {
	if (v == null) return MISSING;
	return (v >= 0 ? '+' : '') + Number(v).toFixed(digits) + '%';
}

/** Percentage points with an explicit sign, e.g. "+2.5 pts". */
export function points(v, digits = 1) {
	if (v == null) return MISSING;
	return (v >= 0 ? '+' : '') + Number(v).toFixed(digits) + ' pts';
}

/** Unit count with precision that suits its size: 0.1234, 12.34, 1,234; whole counts bare. */
export function units(v) {
	if (v == null) return MISSING;
	if (Number.isInteger(v)) return v.toLocaleString('en-US');
	if (Math.abs(v) < 10) return v.toFixed(4);
	if (Math.abs(v) < 1000) return v.toFixed(2);
	return Math.round(v).toLocaleString('en-US');
}

/** Compact amount for chart axes: 950, 12k, 3.4M. */
export function compact(v) {
	const a = Math.abs(v);
	if (a >= 1e6) return (v / 1e6).toFixed(a >= 1e7 ? 0 : 1) + 'M';
	if (a >= 1e3) return Math.round(v / 1e3) + 'k';
	return String(Math.round(v));
}

/** "2026-11-30" -> "30 Nov 2026". */
export function longDate(iso) {
	if (!iso) return MISSING;
	return new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', {
		day: 'numeric',
		month: 'short',
		year: 'numeric',
		timeZone: 'UTC'
	});
}

/** "2023-01-01" -> "Jan 2023". */
export function monthYear(iso) {
	if (!iso) return MISSING;
	return new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', {
		month: 'short',
		year: 'numeric',
		timeZone: 'UTC'
	});
}

/** "snake_case_id" -> "Snake case id"; the fallback label for a key with no display entry. */
export function humanize(key) {
	const s = String(key).replace(/[_-]+/g, ' ').trim();
	return s.charAt(0).toUpperCase() + s.slice(1);
}

/** Label for a bucket id: the display config first, then the allocation entry, then the id. */
export function bucketLabel(display, bucket, fallback) {
	return display?.buckets?.[bucket]?.label ?? fallback ?? humanize(bucket);
}

/** Names for the engine's instrument types; display.types in buckets.yaml overrides them. */
const TYPE_LABELS = {
	equity: 'Equity',
	fixed_income: 'Fixed income',
	money_market: 'Money market',
	cash: 'Cash',
	crypto: 'Crypto'
};

/** Label for a holdings instrument type. */
export function typeLabel(display, type) {
	return display?.types?.[type]?.label ?? TYPE_LABELS[type] ?? humanize(type);
}

/** Label for a commodity: display.commodities when configured, else the symbol. */
export function commodityLabel(display, commodity) {
	return display?.commodities?.[commodity]?.label ?? commodity;
}

/** Notes from the plan as display strings; each entry is a string or {title, text}. */
export function noteLines(notes) {
	return (notes ?? []).map((n) =>
		typeof n === 'string' ? { title: null, text: n } : { title: n.title ?? null, text: n.text ?? '' }
	);
}

/**
 * Words for a plan rule's state. The engine's states are ok, warn, alert and soft; a
 * suspended rule reports ok, so suspension is checked first.
 */
export function ruleState(rule) {
	if (rule.suspended) return { key: 'suspended', word: 'Suspended' };
	switch (rule.state) {
		case 'alert':
			return { key: 'alert', word: 'Over the cap' };
		case 'warn':
			return { key: 'warn', word: 'Below the floor' };
		case 'soft':
			return { key: 'soft', word: 'Off target' };
		case 'ok':
			return { key: 'ok', word: 'Within limits' };
		default:
			return { key: rule.state, word: humanize(rule.state) };
	}
}
