/**
 * WCAG 2 colour contrast helpers. They accept every colour form `parseColor` reads: the hex
 * forms and `rgb()` that design tokens take once read from the page or written in the theme
 * blocks.
 */

import { parseColor } from './color.js';

/** WCAG relative luminance of a colour. */
export function luminance(color) {
	const [r, g, b] = parseColor(color).map((v) => {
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
