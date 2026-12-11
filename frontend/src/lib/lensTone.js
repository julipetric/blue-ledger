/**
 * Chip colours for a lens card, by the lens's position in display.lenses: blue for the lead
 * lens, sun for the second, iris for the third. From the fourth lens on the chip is the neutral
 * band with body ink, and a leading dot carries the lens's place in the series palette
 * (`dot` is the lens position; the consumer wraps it over the palette length), so any number of
 * lenses keeps a readable chip and a distinct colour.
 * @param {number} index
 * @returns {{ bg: string, fg: string, dot?: number }} CSS `var()` references for the chip
 *   background and text, and for lenses from the fourth on the series position of the dot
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
			return { bg: 'var(--band)', fg: 'var(--ink)', dot: index };
	}
}
