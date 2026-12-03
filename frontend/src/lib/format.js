/** Number and label formatting shared by the views. */

/** Whole-dollar amount, e.g. "$1,234"; "—" when missing. */
export function usd(v, prefix = '$') {
	if (v == null) return '—';
	return (
		prefix +
		Number(v).toLocaleString('en-US', { minimumFractionDigits: 0, maximumFractionDigits: 0 })
	);
}

/** Percentage with a fixed number of decimals, e.g. "12.3%"; "—" when missing. */
export function pct(v, digits = 1) {
	if (v == null) return '—';
	return Number(v).toFixed(digits) + '%';
}

/** Percentage with an explicit sign, e.g. "+1.50%". */
export function signedPct(v, digits = 2) {
	if (v == null) return '—';
	return (v >= 0 ? '+' : '') + Number(v).toFixed(digits) + '%';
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

/** Label for a holdings instrument type: display.types when configured, else the type id. */
export function typeLabel(display, type) {
	return display?.types?.[type]?.label ?? humanize(type);
}

/** Notes from the plan as display strings; each entry is a string or {title, text}. */
export function noteLines(notes) {
	return (notes ?? []).map((n) =>
		typeof n === 'string' ? { title: null, text: n } : { title: n.title ?? null, text: n.text ?? '' }
	);
}
