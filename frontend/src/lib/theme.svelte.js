/**
 * The colour theme: 'light' or 'dark', mirrored on <html data-theme>.
 *
 * src/app.html sets the initial value before first paint; this module reads it back, and
 * `toggleTheme()` switches it and stores the reader's choice. Charts re-create themselves
 * when `theme.current` changes, since ECharts applies a theme only at init.
 */

export const theme = $state({ current: 'light' });

export function initTheme() {
	theme.current = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
}

export function toggleTheme() {
	theme.current = theme.current === 'dark' ? 'light' : 'dark';
	document.documentElement.dataset.theme = theme.current;
	try {
		localStorage.setItem('theme', theme.current);
	} catch {
		// Storage can be unavailable (private mode); the choice then lasts for the visit.
	}
}
