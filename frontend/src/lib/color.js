/**
 * Colour parsing shared by the helpers that read design tokens. A token comes from the theme
 * blocks of app.css in whatever form the stylesheet serves it: a CSS minifier shortens
 * `#aabbcc` to `#abc`, and the browser may report a computed colour as `rgb(...)`.
 */

const HEX = /^#([0-9a-f]{3,4}|[0-9a-f]{6}|[0-9a-f]{8})$/i;
const FUNCTIONAL = /^rgba?\(\s*([^)]*?)\s*\)$/i;

/**
 * [r, g, b] (0-255) of a colour written as `#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa`, or
 * `rgb()` / `rgba()` with comma or space separators. Alpha is ignored. Throws on anything else.
 */
export function parseColor(color) {
	const text = String(color).trim();
	const hex = HEX.exec(text);
	if (hex) {
		const digits = hex[1].length <= 4 ? [...hex[1]].map((d) => d + d).join('') : hex[1];
		return [0, 2, 4].map((i) => parseInt(digits.slice(i, i + 2), 16));
	}
	const fn = FUNCTIONAL.exec(text);
	if (fn) {
		const parts = fn[1].split(/[\s,/]+/).filter(Boolean);
		if (parts.length >= 3 && parts.length <= 4) {
			const rgb = parts.slice(0, 3).map(Number);
			if (rgb.every(Number.isFinite)) return rgb;
		}
	}
	throw new Error(`Unreadable colour: ${JSON.stringify(text)}`);
}
