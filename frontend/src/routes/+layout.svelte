<script>
	// Page shell: demo banner (static build), header with the section tabs and the theme
	// switch, then the page. The static build always shows the synthetic dataset, so it says so.
	import '$lib/styles/app.css';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { DATA_MODE } from '$lib/api.js';
	import { theme, initTheme, toggleTheme } from '$lib/theme.svelte.js';

	let { children } = $props();

	const TABS = [
		{ href: '/', label: 'Dashboard' },
		{ href: '/holdings', label: 'Holdings' },
		{ href: '/allocation', label: 'Allocation' },
		{ href: '/alerts', label: 'Alerts' },
		{ href: '/goals', label: 'Goals' }
	];

	onMount(initTheme);

	const isCurrent = (href) =>
		href === '/' ? page.url.pathname === '/' : page.url.pathname.startsWith(href);
</script>

<svelte:head>
	<title>Blue Ledger</title>
</svelte:head>

{#if DATA_MODE === 'static'}
	<p class="demo-banner">
		Synthetic demo data. Every broker, instrument and amount on these pages is fictional.
	</p>
{/if}

<header class="masthead">
	<div class="masthead-inner">
		<a class="wordmark" href="/">
			<svg viewBox="0 0 32 32" aria-hidden="true">
				<rect width="32" height="32" rx="5" />
				<path class="ruling" d="M6 11h20M6 16h20M6 21h20" />
				<path class="margin" d="M11 6v20" />
			</svg>
			Blue Ledger
		</a>
		<nav aria-label="Sections">
			{#each TABS as tab}
				<a href={tab.href} aria-current={isCurrent(tab.href) ? 'page' : undefined}>{tab.label}</a>
			{/each}
		</nav>
		<button class="theme-switch" type="button" onclick={toggleTheme}>
			{theme.current === 'dark' ? 'Light theme' : 'Dark theme'}
		</button>
	</div>
</header>

<main>
	{@render children()}
</main>

<footer>
	<p>Plain-text books kept with beancount, valued through four currency lenses.</p>
</footer>

<style>
	.demo-banner {
		max-width: none;
		margin: 0;
		padding: var(--space-2) var(--space-4);
		background: var(--banner);
		color: var(--banner-ink);
		font-size: var(--step--1);
		text-align: center;
	}

	.masthead {
		border-bottom: var(--rule-width) solid var(--rule-strong);
		background: var(--sheet);
	}

	.masthead-inner {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2) var(--space-6);
		max-width: var(--page-width);
		margin: 0 auto;
		padding: var(--space-3) var(--space-5) 0;
	}

	.wordmark {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
		padding-bottom: var(--space-3);
		color: var(--ink);
		font-size: var(--step-1);
		font-weight: 700;
		letter-spacing: -0.02em;
		text-decoration: none;
	}

	.wordmark svg {
		width: 1.6rem;
		height: 1.6rem;
	}

	.wordmark rect {
		fill: var(--accent);
	}

	.wordmark .ruling {
		stroke: var(--sheet);
		stroke-width: 1.6;
		opacity: 0.75;
	}

	.wordmark .margin {
		stroke: var(--red);
		stroke-width: 1.6;
	}

	nav {
		display: flex;
		gap: var(--space-1);
		order: 3;
		flex-basis: 100%;
		overflow-x: auto;
		scrollbar-width: none;
	}

	nav a {
		padding: var(--space-2) var(--space-3) calc(var(--space-3) - 3px);
		border-bottom: 3px solid transparent;
		color: var(--ink-soft);
		font-weight: 550;
		text-decoration: none;
		white-space: nowrap;
	}

	nav a:hover {
		color: var(--ink);
	}

	nav a[aria-current='page'] {
		color: var(--ink);
		border-bottom-color: var(--accent);
	}

	.theme-switch {
		margin-left: auto;
		margin-bottom: var(--space-3);
		padding: var(--space-1) var(--space-3);
		border: var(--rule-width) solid var(--rule-strong);
		border-radius: var(--radius);
		background: transparent;
		color: var(--ink-soft);
		font: inherit;
		font-size: var(--step--1);
		cursor: pointer;
	}

	.theme-switch:hover {
		color: var(--ink);
	}

	@media (min-width: 52rem) {
		.masthead-inner {
			flex-wrap: nowrap;
		}

		nav {
			order: 0;
			flex-basis: auto;
			align-self: end;
		}

	}

	main {
		max-width: var(--page-width);
		margin: 0 auto;
		padding: var(--space-6) var(--space-5) var(--space-8);
	}

	footer {
		border-top: var(--rule-width) solid var(--rule);
		padding: var(--space-5) 0;
		color: var(--ink-soft);
		font-size: var(--step--1);
	}

	footer p {
		max-width: var(--page-width);
		margin: 0 auto;
		padding: 0 var(--space-5);
	}

	@media (max-width: 30rem) {
		.masthead-inner,
		main,
		footer p {
			padding-left: var(--space-4);
			padding-right: var(--space-4);
		}

		nav {
			gap: 0;
			margin: 0 calc(-1 * var(--space-2));
		}

		nav a {
			padding-left: var(--space-2);
			padding-right: var(--space-2);
			font-size: 0.95rem;
		}
	}
</style>
