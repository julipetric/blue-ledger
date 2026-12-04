import { sveltekit } from '@sveltejs/kit/vite';
import { defineConfig } from 'vite';

export default defineConfig({
	plugins: [sveltekit()],
	server: {
		// The dev server forwards /api/* to the FastAPI backend on loopback, which keeps API
		// calls same-origin without CORS headers and keeps portfolio data off routable interfaces.
		// API_TARGET overrides the backend address.
		proxy: {
			'/api': {
				target: process.env.API_TARGET ?? 'http://127.0.0.1:5001',
				changeOrigin: true
			}
		}
	}
});
