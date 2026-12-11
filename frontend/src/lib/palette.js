/**
 * Pure colour helpers shared by the views and the contrast tests: assigning palette colours to
 * ids by a stable order, tinting treemap tiles, and choosing the text colour for a tile.
 */

import { parseColor } from './color.js';
import { contrast } from './contrast.js';

/** Mix two colours (any form `parseColor` reads): 0 gives `a`, 1 gives `b`. */
export function mix(a, b, f) {
	const [x, y] = [parseColor(a), parseColor(b)];
	return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * f)).join(',')})`;
}

/** Palette entry `index`, wrapping over the palette's length; null for an empty palette. */
export function paletteAt(palette, index) {
	return palette.length === 0 ? null : palette[index % palette.length];
}

/**
 * Position of `id` in a stable colour order: its place among the `declared` ids, otherwise after
 * them at its place in `rest`. The result does not depend on the order ids are visited in, so an
 * id keeps its colour when a view sorts or filters its rows.
 */
export function paletteIndex(declared, id, rest = []) {
	const at = declared.indexOf(id);
	if (at >= 0) return at;
	const extra = rest.filter((r) => !declared.includes(r)).indexOf(id);
	return declared.length + Math.max(0, extra);
}

/** The palette colour of `id` by the stable order of `paletteIndex`. */
export function paletteFor(palette, declared, id, rest = []) {
	return paletteAt(palette, paletteIndex(declared, id, rest));
}

/**
 * The text colour for a tile of `background`: `onAccent` (the theme's text on solid accent
 * surfaces) when it reaches 4.5:1 there, otherwise whichever of it and body `ink` has the
 * higher contrast.
 */
export function labelFor(background, onAccent, ink) {
	if (contrast(onAccent, background) >= 4.5) return onAccent;
	return contrast(ink, background) >= contrast(onAccent, background) ? ink : onAccent;
}

/**
 * Range of the fraction a position tile is tinted from its broker colour toward the sheet. Tiles
 * at a lower fraction are mid-tones in the dark theme, where neither the dark nor the light
 * label colour reaches 4.5:1; from 0.6 up every series colour does in both themes.
 */
export const TILE_MIX = [0.6, 0.8];

/** Tint fraction of position `j` of `n` in a broker, spread evenly over TILE_MIX. */
export function tileMix(j, n) {
	const [lo, hi] = TILE_MIX;
	return lo + ((hi - lo) * j) / Math.max(1, n - 1);
}
