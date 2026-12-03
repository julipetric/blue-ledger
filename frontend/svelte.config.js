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
		})
	}
};

export default config;
