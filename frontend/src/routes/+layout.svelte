<script>
	// Page shell: demo banner, header with the section tabs, the account menu and the theme
	// switch, a strip for what changes the numbers on screen (saved settings, an expired
	// session, unavailable accounts, a sandbox), then the page. A session that still owes the
	// authenticator code shows the code prompt instead of the page. The page area is keyed by
	// the data revision, so a new portfolio or new settings re-mount the open page with fresh
	// data.
	import '$lib/styles/app.css';
	import { onMount } from 'svelte';
	import { page } from '$app/state';
	import { goto } from '$app/navigation';
	import { DATA_MODE } from '$lib/api.js';
	import { auth, initAuth, isSandbox, isSignedIn } from '$lib/auth.svelte.js';
	import { account } from '$lib/account.svelte.js';
	import { settingsState, savedDocument, resetDocument } from '$lib/settings.svelte.js';
	import { revision } from '$lib/revision.svelte.js';
	import AccountMenu from '$lib/components/AccountMenu.svelte';
	import Onboarding from '$lib/components/Onboarding.svelte';
	import SecondFactor from '$lib/components/SecondFactor.svelte';
	import AssistantLauncher from '$lib/components/AssistantLauncher.svelte';
	import { theme, initTheme, toggleTheme } from '$lib/theme.svelte.js';
	import { i18n, t, initLocale, setLocale } from '$lib/i18n.svelte.js';
	import { LOCALES } from '$lib/i18n.js';

	let { children } = $props();

	// Marks where a link goes inside a translated sentence, so each language orders the link itself.
	const LINK = '\u0000';

	const TABS = [
		{ href: '/', label: 'layout.tab.dashboard' },
		{ href: '/holdings', label: 'layout.tab.holdings' },
		{ href: '/allocation', label: 'layout.tab.allocation' },
		{ href: '/alerts', label: 'layout.tab.alerts' },
		{ href: '/goals', label: 'layout.tab.goals' },
		{ href: '/assistant', label: 'layout.tab.assistant' },
		{ href: '/settings', label: 'layout.tab.settings' },
		{ href: '/privacy', label: 'layout.tab.privacy' },
		{ href: '/journal', label: 'layout.tab.journal', ownBookOnly: true }
	];

	onMount(() => {
		initTheme();
		initLocale();
		initAuth();
		savedDocument();
	});

	// A recovery link that lands on any page continues at the reset page.
	$effect(() => {
		if (auth.recovery && page.url.pathname !== '/login/reset') goto('/login/reset');
	});

	// The sign-in pages show no portfolio data, and a sign-in changes the revision while their
	// form is still reporting its outcome: they are not re-mounted by it.
	let onLogin = $derived(page.url.pathname.startsWith('/login'));
	let signedIn = $derived(isSignedIn() && !auth.needsCode);
	let ownBook = $derived(signedIn && !!account.book);
	let tabs = $derived(TABS.filter((tab) => !tab.ownBookOnly || ownBook));
	let needsOnboarding = $derived(signedIn && account.ready && !account.book);
	// Pages that need no portfolio stay reachable while the authenticator code is outstanding.
	const OPEN_PATHS = ['/login', '/privacy'];
	let askForCode = $derived(
		isSignedIn() && auth.needsCode && !auth.expired && !OPEN_PATHS.some((p) => page.url.pathname.startsWith(p))
	);
	let recomputed = $derived(!ownBook && settingsState.custom && settingsState.status === 'applied');

	/** @type {HTMLElement | undefined} */
	let nav = $state();

	// Where the tabs overflow (narrow screens), the current tab is scrolled into view inside the
	// tab row; the page itself does not move.
	$effect(() => {
		page.url.pathname;
		tabs.length;
		const current = nav?.querySelector('[aria-current="page"]');
		if (!nav || !current) return;
		const row = nav.getBoundingClientRect();
		const tab = current.getBoundingClientRect();
		if (tab.left < row.left) nav.scrollLeft -= row.left - tab.left;
		else if (tab.right > row.right) nav.scrollLeft += tab.right - row.right;
	});

	const isCurrent = (href) =>
		href === '/' ? page.url.pathname === '/' : page.url.pathname.startsWith(href);
</script>

<svelte:head>
	<title>Blue Ledger</title>
</svelte:head>

{#if DATA_MODE === 'static' && !ownBook}
	<p class="demo-banner">{t('layout.demoBanner')}</p>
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
		<nav aria-label={t('layout.sections')} bind:this={nav}>
			{#each tabs as tab}
				<a
						href={tab.href}
						class:featured={tab.href === '/assistant'}
						aria-current={isCurrent(tab.href) ? 'page' : undefined}
					>
						{#if tab.href === '/assistant'}
							<svg viewBox="0 0 24 24" aria-hidden="true">
								<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
								<path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" />
							</svg>
						{/if}
						{t(tab.label)}
					</a>
			{/each}
		</nav>
		<div class="tools">
			<AccountMenu />
			<div class="language-switch">
				<select
					aria-label={t('common.language')}
					value={i18n.locale}
					onchange={(e) => setLocale(e.currentTarget.value)}
				>
					{#each Object.entries(LOCALES) as [code, name]}
						<option value={code}>{name}</option>
					{/each}
				</select>
			</div>
			<button class="theme-switch" type="button" onclick={toggleTheme}>
				{theme.current === 'dark' ? t('layout.theme.light') : t('layout.theme.dark')}
			</button>
		</div>
	</div>
</header>

<main>
	{#if auth.expired}
		{@const [before, after] = t('layout.sessionExpired', { link: LINK }).split(LINK)}
		<p class="notice alert strip" role="alert">
			{before}<a href="/login">{t('layout.signInAgain')}</a>{after}
		</p>
	{/if}
	{#if account.unavailable}
		<p class="notice strip" role="status">{t('layout.accountsUnavailable')}</p>
	{/if}
	{#if settingsState.status === 'rejected'}
		<div class="notice alert strip" role="alert">
			<p>{t('layout.settingsRejected')}</p>
			<ul>
				{#each settingsState.messages as message}<li>{message}</li>{/each}
			</ul>
			<p><button class="btn small" type="button" onclick={() => resetDocument({ remount: true })}>{t('layout.resetDemo')}</button></p>
		</div>
	{:else if settingsState.status === 'unreachable' && settingsState.custom}
		<p class="notice strip" role="status">
			{t('layout.settingsUnreachable')}
			<a href="/settings">{t('layout.openSettings')}</a>
		</p>
	{:else if recomputed}
		<p class="notice strip" role="status">
			{t('layout.recomputed')}
			<a href="/settings">{t('layout.editSettings')}</a>
		</p>
	{/if}
	{#if signedIn && isSandbox()}
		{@const [before, after] = t('layout.sandbox.create', { link: LINK }).split(LINK)}
		<p class="notice strip" role="status">
			{t('layout.sandbox.note')}
			{before}<a href="/login">{t('layout.sandbox.createLink')}</a>{after}
		</p>
	{/if}
	{#if signedIn && auth.loadError}
		<p class="notice alert strip" role="alert">{auth.loadError}</p>
	{/if}
	{#if askForCode}
		<SecondFactor />
	{:else}
		{#if needsOnboarding}<Onboarding />{/if}
		{#key onLogin ? -1 : revision.n}
			{@render children()}
		{/key}
	{/if}
</main>

<AssistantLauncher />

<footer>
	<p>
		{t('layout.footer')}
		<a href="/privacy">{t('layout.footer.privacy')}</a>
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

	/* The tabs sit on a row of their own below the wordmark and the account controls, so
	   none is cut off at any width. */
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

	/* The assistant tab is a filled pill so it reads as the entry point of the product. */
	nav a.featured {
		display: inline-flex;
		align-items: center;
		gap: var(--space-1);
		align-self: center;
		margin-bottom: calc(var(--space-3) - 3px);
		padding: var(--space-1) var(--space-3);
		border: var(--rule-width) solid var(--accent);
		border-radius: 999px;
		background: var(--accent);
		color: var(--sheet);
	}

	nav a.featured:hover {
		color: var(--sheet);
		filter: brightness(1.08);
	}

	nav a.featured[aria-current='page'] {
		color: var(--sheet);
		box-shadow: 0 0 0 2px var(--sheet), 0 0 0 4px var(--accent);
	}

	nav a.featured svg {
		width: 1rem;
		height: 1rem;
		fill: currentColor;
		flex: none;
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

	.language-switch {
		margin-bottom: var(--space-3);
	}

	.language-switch select {
		padding: var(--space-1) var(--space-2);
		border: var(--rule-width) solid var(--rule-strong);
		border-radius: var(--radius);
		background: transparent;
		color: var(--ink-soft);
		font: inherit;
		font-size: var(--step--1);
		cursor: pointer;
	}

	.language-switch select:hover {
		color: var(--ink);
	}

	.theme-switch:hover {
		color: var(--ink);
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
