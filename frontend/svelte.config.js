import adapter from '@sveltejs/adapter-static';

/** @type {import('@sveltejs/kit').Config} */
const config = {
	compilerOptions: {
		// Runes mode everywhere except dependencies.
		runes: ({ filename }) => (filename.split(/[/\\]/).includes('node_modules') ? undefined : true)
	},
	kit: {
		// Single-page app: every unmatched path is served index.html and routed client-side.
		adapter: adapter({
			fallback: 'index.html'
		}),
		// Content-Security-Policy, delivered as a <meta> tag with a hash for SvelteKit's inline
		// bootstrap script (its content changes every build, so a header cannot carry it).
		// 'wasm-unsafe-eval' lets Pyodide compile WebAssembly; no 'unsafe-eval' is needed.
		// connect-src admits Supabase Auth; the engine worker itself talks to the origin only.
		csp: {
			mode: 'hash',
			directives: {
				'default-src': ['self'],
				'script-src': ['self', 'wasm-unsafe-eval'],
				'worker-src': ['self'],
				'connect-src': ['self', 'https://*.supabase.co'],
				'style-src': ['self', 'unsafe-inline'],
				'img-src': ['self', 'data:'],
				'font-src': ['self', 'data:'],
				'object-src': ['none'],
				'base-uri': ['self']
			}
		}
	}
};

export default config;
