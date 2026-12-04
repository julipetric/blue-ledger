// Applies the theme before first paint so a dark-theme reader never sees a light flash.
// The stored choice wins; without one, the system preference decides.
(function () {
	var stored = null;
	try {
		stored = localStorage.getItem('theme');
	} catch (e) {}
	var dark = stored ? stored === 'dark' : matchMedia('(prefers-color-scheme: dark)').matches;
	document.documentElement.dataset.theme = dark ? 'dark' : 'light';
})();
