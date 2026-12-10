/**
 * Chip colours for a lens card, by the lens's position in display.lenses: blue for the lead
 * lens, sun for the second, iris for the third, and the neutral band for every lens after
 * that, so any number of lenses keeps a readable chip.
 * @param {number} index
 * @returns {{ bg: string, fg: string }} CSS `var()` references for the chip background and text
 */
export function lensTone(index) {
	switch (index) {
		case 0:
			return { bg: 'var(--accent-wash)', fg: 'var(--accent)' };
		case 1:
			return { bg: 'var(--sun-wash)', fg: 'var(--sun-ink)' };
		case 2:
			return { bg: 'var(--iris-wash)', fg: 'var(--iris-ink)' };
		default:
			return { bg: 'var(--band)', fg: 'var(--ink-soft)' };
	}
}
