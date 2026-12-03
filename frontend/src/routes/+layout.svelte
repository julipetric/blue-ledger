<script>
	// Navigation shell: one link per top-level view, each backed by a folder under src/routes/.
	// The static build always shows the synthetic dataset, so it carries a banner saying so.
	import { DATA_MODE } from '$lib/api.js';
	let { children } = $props();
</script>

<svelte:head>
	<title>Blue Ledger</title>
</svelte:head>

{#if DATA_MODE === 'static'}
	<div class="demo-banner" role="note">Synthetic demo data — every broker, instrument and amount is fictional.</div>
{/if}

<header>
	<h1>Blue Ledger</h1>
	<nav>
		<a href="/">Dashboard</a>
		<a href="/holdings">Holdings</a>
		<a href="/allocation">Allocation</a>
		<a href="/alerts">Alerts</a>
		<a href="/goals">Goals</a>
	</nav>
</header>

<main>
	{@render children()}
</main>

<style>
	header {
		display: flex;
		align-items: center;
		gap: 2rem;
		padding: 0.75rem 1.5rem;
		background: #1a1a2e;
		color: #fff;
	}

	h1 {
		font-size: 1.1rem;
		font-weight: 600;
		margin: 0;
		white-space: nowrap;
	}

	nav {
		display: flex;
		gap: 1rem;
	}

	nav a {
		color: #ccc;
		text-decoration: none;
		padding: 0.25rem 0.75rem;
		border-radius: 4px;
		font-size: 0.9rem;
		transition: background 0.15s;
	}

	nav a:hover {
		background: rgba(255, 255, 255, 0.1);
		color: #fff;
	}

	.demo-banner {
		background: #fef3c7;
		color: #78350f;
		text-align: center;
		font-size: 0.85rem;
		padding: 0.35rem 1rem;
	}

	main {
		padding: 1.5rem;
		max-width: 1200px;
		margin: 0 auto;
	}
</style>
