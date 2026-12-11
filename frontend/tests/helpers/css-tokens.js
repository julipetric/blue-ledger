/**
 * Reads the design tokens of the two theme blocks of app.css.
 *
 * `light` is the `:root, :root[data-theme='light']` block and `dark` the
 * `:root[data-theme='dark']` block. Each maps a token name (`--paper`) to its trimmed value;
 * `--series` stays the raw comma list. Comments are ignored.
 */

const LIGHT_SELECTOR = /:root\s*,\s*:root\[data-theme=(['"])light\1\]\s*\{([^}]*)\}/;
const DARK_SELECTOR = /:root\[data-theme=(['"])dark\1\]\s*\{([^}]*)\}/;
const DECLARATION = /(--[\w-]+)\s*:\s*([^;]+);/g;

function declarations(body) {
	const tokens = {};
	for (const [, name, value] of body.matchAll(DECLARATION)) tokens[name] = value.trim();
	return tokens;
}

export function themeTokens(cssText) {
	const css = cssText.replace(/\/\*[\s\S]*?\*\//g, '');
	const light = css.match(LIGHT_SELECTOR);
	const dark = css.match(DARK_SELECTOR);
	if (!light) throw new Error("theme block `:root, :root[data-theme='light']` not found");
	if (!dark) throw new Error("theme block `:root[data-theme='dark']` not found");
	return { light: declarations(light[2]), dark: declarations(dark[2]) };
}
