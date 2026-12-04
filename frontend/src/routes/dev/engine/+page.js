import { error } from '@sveltejs/kit';

// Developer check page: available in `vite dev` and in builds made with VITE_ENGINE_CHECK=1
// (used to verify a production bundle). The app is a client-rendered SPA with no prerendering,
// so in any other build the route is part of the bundle but answers 404.
export function load() {
	if (!import.meta.env.DEV && !import.meta.env.VITE_ENGINE_CHECK) error(404, 'Not found');
}
