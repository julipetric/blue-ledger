/**
 * WCAG 2 colour contrast helpers. They accept `#rrggbb` and `rgb(r,g,b)` colours, the two
 * forms design tokens take once read from the page or written in the theme blocks.
 */

/** [r, g, b] of a `#rrggbb` or `rgb(r,g,b)` colour. */
export function channels(color) {
	if (color.startsWith('#')) return [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
	return color.match(/\d+(\.\d+)?/g).slice(0, 3).map(Number);
}

/** WCAG relative luminance of a colour. */
export function luminance(color) {
	const [r, g, b] = channels(color).map((v) => {
		const c = v / 255;
		return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio between two colours, from 1 to 21. */
export function contrast(a, b) {
	const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
	return (hi + 0.05) / (lo + 0.05);
}
