import adapter from '@sveltejs/adapter-static';

// The local Supabase stack (`npx supabase start`) answers on loopback; only the dev server's
// policy admits it.
const LOCAL_AUTH = process.argv.includes('dev') ? ['http://127.0.0.1:54321', 'http://localhost:54321'] : [];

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
				'connect-src': ['self', 'https://*.supabase.co', ...LOCAL_AUTH],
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
