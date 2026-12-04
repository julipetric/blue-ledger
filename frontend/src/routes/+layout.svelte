<script>
	// Page shell: demo banner, header with the section tabs, the account menu and the theme
	// switch, a strip for what changes the numbers on screen (saved settings, an expired
	// session, unavailable accounts, a guest portfolio, a computation in progress), then the
	// page. A signed-in session whose vault is still locked shows the Unlock card instead of
	// the page. The page area is keyed by the data revision, so a new portfolio or new
	// settings re-mount the open page with fresh data.
	import '$lib/styles/app.css';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { DATA_MODE } from '$lib/api.js';
	import { auth, account, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import { vault, initVault } from '$lib/vault.svelte.js';
	import { settingsState, savedDocument, resetDocument } from '$lib/settings.svelte.js';
	import { revision } from '$lib/revision.svelte.js';
	import AccountMenu from '$lib/components/AccountMenu.svelte';
	import Onboarding from '$lib/components/Onboarding.svelte';
	import Unlock from '$lib/components/Unlock.svelte';
	import { theme, initTheme, toggleTheme } from '$lib/theme.svelte.js';

	let { children } = $props();

	const TABS = [
		{ href: '/', label: 'Dashboard' },
		{ href: '/holdings', label: 'Holdings' },
		{ href: '/allocation', label: 'Allocation' },
		{ href: '/alerts', label: 'Alerts' },
		{ href: '/goals', label: 'Goals' },
		{ href: '/assistant', label: 'Assistant' },
		{ href: '/settings', label: 'Settings' },
		{ href: '/journal', label: 'Journal', ownBookOnly: true }
	];

	onMount(() => {
		initTheme();
		initAuth();
		initVault();
		savedDocument();
	});

	// A recovery link that lands on any page continues at the reset page.
	$effect(() => {
		if (auth.recovery && page.url.pathname !== '/login/reset') goto('/login/reset');
	});

	// The sign-in pages show no portfolio data, and a sign-in changes the revision while their
	// form is still reporting its outcome: they are not re-mounted by it.
	let onLogin = $derived(page.url.pathname.startsWith('/login'));
	let ownBook = $derived(vault.open && vault.hasBook);
	let tabs = $derived(TABS.filter((t) => !t.ownBookOnly || ownBook));
	let needsOnboarding = $derived(vault.open && !vault.hasBook);
	// Pages that need no portfolio stay reachable while the vault is locked.
	const OPEN_PATHS = ['/login', '/privacy'];
	let locked = $derived(
		vault.ready &&
			isSignedIn() &&
			!auth.expired &&
			!vault.open &&
			!OPEN_PATHS.some((p) => page.url.pathname.startsWith(p))
	);
	let recomputed = $derived(!ownBook && settingsState.custom && settingsState.status === 'applied');

	const isCurrent = (href) =>
		href === '/' ? page.url.pathname === '/' : page.url.pathname.startsWith(href);
</script>

<svelte:head>
	<title>Blue Ledger</title>
</svelte:head>

{#if DATA_MODE === 'static' && !ownBook}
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
			{#each tabs as tab}
				<a href={tab.href} aria-current={isCurrent(tab.href) ? 'page' : undefined}>{tab.label}</a>
			{/each}
		</nav>
		<div class="tools">
			<AccountMenu />
			<button class="theme-switch" type="button" onclick={toggleTheme}>
				{theme.current === 'dark' ? 'Light theme' : 'Dark theme'}
			</button>
		</div>
	</div>
</header>

<main>
	{#if auth.expired}
		<p class="notice alert strip" role="alert">
			Your session expired. <a href="/login">Sign in again</a> to see your portfolio.
		</p>
	{/if}
	{#if account.unavailable}
		<p class="notice strip" role="status">Accounts are unavailable right now. The pages show the demo portfolio.</p>
	{/if}
	{#if settingsState.status === 'rejected'}
		<div class="notice alert strip" role="alert">
			<p>The settings saved in this browser were rejected, so the pages show the demo.</p>
			<ul>
				{#each settingsState.messages as message}<li>{message}</li>{/each}
			</ul>
			<p><button class="btn small" type="button" onclick={() => resetDocument({ remount: true })}>Reset demo</button></p>
		</div>
	{:else if settingsState.status === 'unreachable' && settingsState.custom}
		<p class="notice strip" role="status">
			Your saved settings cannot be applied because the compute service is not reachable from here. The pages
			show the demo data.
			<a href="/settings">Open settings</a>
		</p>
	{:else if recomputed}
		<p class="notice strip" role="status">
			These views are recomputed with the settings saved in this browser.
			<a href="/settings">Edit settings</a>
		</p>
	{/if}
	{#if vault.mode === 'guest'}
		<p class="notice strip" role="status">
			Guest portfolio. Stored only in this browser. Nothing is sent to the server.
			<a href="/login">Create an account</a> to keep it encrypted on every device.
		</p>
	{/if}
	{#if vault.computing}
		<p class="notice strip" role="status" aria-live="polite">
			Computing your portfolio in this browser{vault.stage ? `: ${vault.stage}` : ''}…
		</p>
	{/if}
	{#if locked}
		<Unlock />
	{:else}
		{#if needsOnboarding}<Onboarding />{/if}
		{#key onLogin ? -1 : revision.n}
			{@render children()}
		{/key}
	{/if}
</main>

<footer>
	<p>
		Plain-text books kept with beancount, valued in the currencies you choose.
		<a href="/privacy">Privacy</a>
	</p>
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
		white-space: nowrap;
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

	.tools {
		display: flex;
		align-items: flex-start;
		gap: var(--space-2);
		min-width: 0;
		max-width: 100%;
		margin-left: auto;
	}

	.strip {
		max-width: none;
		margin-bottom: var(--space-5);
	}

	.theme-switch {
		margin-bottom: var(--space-3);
		padding: var(--space-1) var(--space-3);
		border: var(--rule-width) solid var(--rule-strong);
		border-radius: var(--radius);
		background: transparent;
		color: var(--ink-soft);
		font: inherit;
		font-size: var(--step--1);
		white-space: nowrap;
		cursor: pointer;
	}

	.theme-switch:hover {
		color: var(--ink);
	}

	/* The tabs share the row with the wordmark and the account controls only where all seven
	   fit; below that width they sit on a row of their own, so none is cut off. */
	@media (min-width: 90rem) {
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
