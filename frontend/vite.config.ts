import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

export default defineConfig({
	plugins: [sveltekit()],
	server: {
		// The dev server forwards /api/* to the FastAPI backend on loopback, which keeps API
		// calls same-origin without CORS headers and keeps portfolio data off routable interfaces.
		proxy: {
			'/api': {
				target: 'http://127.0.0.1:5001',
				changeOrigin: true
			}
		}
	}
});
