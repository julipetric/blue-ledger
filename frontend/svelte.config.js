import adapter from '@sveltejs/adapter-static';

// The local Supabase stack (`npx supabase start`) answers on loopback; only the dev server's
// policy admits it.
const LOCAL_AUTH = process.argv.includes('dev') ? ['http://127.0.0.1:54321', 'http://localhost:54321'] : [];

// The sign-in service's origin, when the build knows it: the page may then talk to that one
// project and not to every Supabase project. The Vercel marketplace integration exposes the
// project URL under these names at build time; without any of them the policy admits the
// Supabase domain as a whole.
function supabaseOrigin() {
	const url = process.env.PUBLIC_SUPABASE_URL || process.env.SUPABASE_URL || process.env.NEXT_PUBLIC_SUPABASE_URL;
	if (!url) return null;
	try {
		const { origin, protocol } = new URL(url);
		return protocol === 'https:' ? origin : null;
	} catch {
		return null;
	}
}

const SUPABASE = supabaseOrigin() ?? 'https://*.supabase.co';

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
		// connect-src admits the Supabase project's Auth API (the whole Supabase domain when the
		// build does not know the project's URL); the engine worker itself talks to the origin only.
		// form-action keeps a submitted form on this origin.
		csp: {
			mode: 'hash',
			directives: {
				'default-src': ['self'],
				'script-src': ['self', 'wasm-unsafe-eval'],
				'worker-src': ['self'],
				'connect-src': ['self', SUPABASE, ...LOCAL_AUTH],
				'style-src': ['self', 'unsafe-inline'],
				'img-src': ['self', 'data:'],
				'font-src': ['self', 'data:'],
				'object-src': ['none'],
				'base-uri': ['self'],
				'form-action': ['self']
			}
		}
	}
};

export default config;
