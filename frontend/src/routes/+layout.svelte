<script>
	// Page shell. From 64rem up the header is a fixed left rail: wordmark, the section list
	// (the assistant first, as its own entry), then the account menu, language and theme at the
	// foot. Below that it is a compact sticky top bar with the section list as a horizontally
	// scrolling tab row under it, and language and theme folded into a small menu. The content
	// column holds the demo banner, a strip for what changes the numbers on screen (saved
	// settings, an expired session, unavailable accounts, a sandbox), then the page. A session
	// that still owes the authenticator code shows the code prompt instead of the page. The page
	// area is keyed by the data revision, so a new portfolio or new settings re-mount the open
	// page with fresh data.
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

	// Section icons: 24x24 path data, drawn as strokes. The assistant has no icon: its entry
	// carries a sun dot.
	const ICONS = {
		dashboard: ['M4 4h7v7H4z', 'M13 4h7v4h-7z', 'M13 11h7v9h-7z', 'M4 14h7v6H4z'],
		holdings: ['M12 3l9 5-9 5-9-5z', 'M3 12.5l9 5 9-5', 'M3 16.5l9 5 9-5'],
		allocation: ['M12 3a9 9 0 1 0 9 9', 'M14 3.2A9 9 0 0 1 20.8 10H14z'],
		alerts: ['M6 16v-5a6 6 0 0 1 12 0v5l1.5 2h-15z', 'M10 21h4'],
		goals: ['M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18z', 'M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z', 'M12 12h.01'],
		settings: ['M4 7h9', 'M17 7h3', 'M4 17h3', 'M11 17h9', 'M15 4v6', 'M9 14v6'],
		privacy: ['M12 3l8 3v6c0 4.5-3.2 8-8 9-4.8-1-8-4.5-8-9V6z', 'M9 12l2 2 4-4'],
		journal: ['M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z', 'M5 17a3 3 0 0 1 3-3h11']
	};

	// The assistant leads the list: it is the product's centre, not one section among nine.
	const TABS = [
		{ href: '/assistant', label: 'layout.tab.assistant', icon: 'assistant' },
		{ href: '/', label: 'layout.tab.dashboard', icon: 'dashboard' },
		{ href: '/holdings', label: 'layout.tab.holdings', icon: 'holdings' },
		{ href: '/allocation', label: 'layout.tab.allocation', icon: 'allocation' },
		{ href: '/alerts', label: 'layout.tab.alerts', icon: 'alerts' },
		{ href: '/goals', label: 'layout.tab.goals', icon: 'goals' },
		{ href: '/settings', label: 'layout.tab.settings', icon: 'settings' },
		{ href: '/privacy', label: 'layout.tab.privacy', icon: 'privacy' },
		{ href: '/journal', label: 'layout.tab.journal', icon: 'journal', ownBookOnly: true }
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

	// Below the rail breakpoint, language and theme sit in a menu that a click outside or Escape
	// closes; the rail shows them inline and hides the menu button.
	let prefsOpen = $state(false);
	/** @type {HTMLElement | undefined} */
	let prefs = $state();

	function leavePrefs(e) {
		if (!prefsOpen) return;
		if (e.type === 'keydown') {
			if (e.key !== 'Escape') return;
			prefsOpen = false;
			prefs?.querySelector('button')?.focus();
		} else if (e.isTrusted && prefs && !e.composedPath().includes(prefs)) {
			prefsOpen = false;
		}
	}
</script>

<svelte:head>
	<title>Blue Ledger</title>
</svelte:head>

<svelte:window onclick={leavePrefs} onkeydown={leavePrefs} onfocusin={leavePrefs} />

<a class="skip" href="#main">{t('layout.skip')}</a>

<div class="shell">
	<header class="masthead">
		<a class="wordmark" href="/">
			<svg viewBox="0 0 28 28" aria-hidden="true" focusable="false">
				<rect class="square" width="28" height="28" rx="8" />
				<rect class="line" x="7" y="8" width="14" height="2.4" rx="1.2" />
				<rect class="line" x="7" y="13" width="14" height="2.4" rx="1.2" />
				<rect class="short" x="7" y="18" width="9" height="2.4" rx="1.2" />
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
					{#if tab.icon === 'assistant'}
						<i class="sun-dot" aria-hidden="true"></i>
					{:else}
						<svg class="icon" viewBox="0 0 24 24" aria-hidden="true">
							{#each ICONS[tab.icon] as d}<path {d} />{/each}
						</svg>
					{/if}
					{t(tab.label)}
				</a>
			{/each}
		</nav>
		<div class="tools">
			<AccountMenu />
			<div class="prefs" bind:this={prefs}>
				<button
					class="prefs-toggle"
					type="button"
					aria-label={t('layout.preferences')}
					title={t('layout.preferences')}
					aria-expanded={prefsOpen}
					aria-controls="prefs-body"
					onclick={() => (prefsOpen = !prefsOpen)}
				>
					<svg viewBox="0 0 24 24" aria-hidden="true">
						<path d="M4 7h9M17 7h3M4 17h3M11 17h9M15 4v6M9 14v6" />
					</svg>
				</button>
				<div class="prefs-body" id="prefs-body" class:open={prefsOpen}>
					<select
						aria-label={t('common.language')}
						value={i18n.locale}
						onchange={(e) => setLocale(e.currentTarget.value)}
					>
						{#each Object.entries(LOCALES) as [code, name]}
							<option value={code}>{name}</option>
						{/each}
					</select>
					<button
						class="theme-switch"
						type="button"
						aria-label={theme.current === 'dark' ? t('layout.theme.light') : t('layout.theme.dark')}
						title={theme.current === 'dark' ? t('layout.theme.light') : t('layout.theme.dark')}
						onclick={toggleTheme}
					>
						<svg viewBox="0 0 24 24" aria-hidden="true">
							{#if theme.current === 'dark'}
								<path d="M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z" />
								<path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" />
							{:else}
								<path d="M20 14.5A8.5 8.5 0 0 1 9.5 4a8.5 8.5 0 1 0 10.5 10.5z" />
							{/if}
						</svg>
					</button>
				</div>
			</div>
		</div>
	</header>

	<div class="content">
		{#if DATA_MODE === 'static' && !ownBook}
			<p class="demo-banner">{t('layout.demoBanner')}</p>
		{/if}

		<main id="main">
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

		<footer>
			<p>
				{t('layout.footer')}
				<a href="/privacy">{t('layout.footer.privacy')}</a>
			</p>
		</footer>
	</div>
</div>

<AssistantLauncher />

<style>
	.skip {
		position: fixed;
		top: var(--space-2);
		left: var(--space-2);
		z-index: 100;
		padding: var(--space-2) var(--space-4);
		border-radius: var(--radius-control);
		background: var(--accent);
		color: var(--on-accent);
		font-weight: 600;
		text-decoration: none;
		transform: translateY(-200%);
	}

	.skip:focus-visible {
		transform: none;
	}

	.demo-banner {
		max-width: none;
		margin: 0;
		padding: var(--space-2) var(--space-4);
		background: var(--sun-wash);
		color: var(--sun-ink);
		font-size: var(--step--1);
		text-align: center;
	}

	/* ─── Top bar (below 64rem) ─────────────────────────────────────────── */

	.masthead {
		position: sticky;
		top: 0;
		z-index: 40;
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		grid-template-areas:
			'brand tools'
			'tabs tabs';
		align-items: center;
		gap: 0 var(--space-3);
		padding: var(--space-2) var(--space-4) 0;
		border-bottom: var(--rule-width) solid var(--rule);
		background: var(--sheet);
	}

	.wordmark {
		grid-area: brand;
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
		justify-self: start;
		color: var(--ink);
		font-family: var(--font-display);
		font-size: 1.3rem;
		font-weight: 700;
		letter-spacing: -0.015em;
		text-decoration: none;
		white-space: nowrap;
	}

	/* The square keeps the hero blue in both themes so the white and sun lines read on it. */
	.wordmark svg {
		flex: none;
		width: 1.75rem;
		height: 1.75rem;
	}

	.wordmark rect.square {
		fill: var(--hero);
	}

	.wordmark rect.line {
		fill: var(--on-hero);
	}

	.wordmark rect.short {
		fill: var(--sun);
	}

	/* The section list is a row of its own below the bar; it scrolls sideways so no tab is cut
	   off at any width. */
	nav {
		grid-area: tabs;
		display: flex;
		gap: var(--space-1);
		margin: 0 calc(-1 * var(--space-2));
		overflow-x: auto;
		scrollbar-width: none;
	}

	nav a {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
		padding: var(--space-2) var(--space-3) calc(var(--space-3) - 3px);
		border-bottom: 3px solid transparent;
		color: var(--ink-soft);
		font-weight: 550;
		text-decoration: none;
		white-space: nowrap;
		transition: color 120ms ease;
	}

	nav a:hover {
		color: var(--ink);
	}

	nav a[aria-current='page'] {
		color: var(--ink);
		border-bottom-color: var(--accent);
	}

	nav .icon {
		display: none;
		width: 1.25rem;
		height: 1.25rem;
		flex: none;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.75;
		stroke-linecap: round;
		stroke-linejoin: round;
	}

	/* The assistant's dot: the brand sun on the solid accent entry. A ring in the text-on-accent
	   colour keeps its edge visible where the sun and the accent are close in lightness (dark
	   theme). */
	nav .sun-dot {
		display: block;
		flex: none;
		width: 0.5rem;
		height: 0.5rem;
		border-radius: 50%;
		background: var(--sun);
		box-shadow: 0 0 0 1.5px var(--on-accent);
	}

	/* The assistant is a filled pill so it reads as the entry point of the product. */
	nav a.featured {
		align-self: center;
		margin-bottom: calc(var(--space-3) - 3px);
		padding: var(--space-1) var(--space-3);
		border: var(--rule-width) solid var(--accent);
		border-radius: 999px;
		background: var(--accent);
		color: var(--on-accent);
	}

	nav a.featured:hover {
		border-color: color-mix(in srgb, var(--accent) 88%, var(--ink));
		background: color-mix(in srgb, var(--accent) 88%, var(--ink));
		color: var(--on-accent);
	}

	nav a.featured[aria-current='page'] {
		color: var(--on-accent);
		box-shadow:
			0 0 0 2px var(--sheet),
			0 0 0 4px var(--accent);
	}

	.tools {
		grid-area: tools;
		display: flex;
		align-items: center;
		gap: var(--space-2);
		min-width: 0;
	}

	.prefs-toggle,
	.theme-switch {
		display: inline-grid;
		place-items: center;
		width: var(--control-height-small);
		height: var(--control-height-small);
		padding: 0;
		border: var(--rule-width) solid var(--control-border);
		border-radius: var(--radius-control);
		background: var(--sheet);
		color: var(--ink-soft);
		cursor: pointer;
		transition:
			background-color 120ms ease,
			color 120ms ease;
	}

	.prefs-toggle:hover,
	.theme-switch:hover {
		background: var(--band);
		color: var(--ink);
	}

	.prefs-toggle svg,
	.theme-switch svg {
		width: 1.1rem;
		height: 1.1rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 1.75;
		stroke-linecap: round;
		stroke-linejoin: round;
	}

	.prefs-body {
		position: absolute;
		top: 100%;
		right: var(--space-3);
		z-index: 10;
		display: none;
		align-items: center;
		gap: var(--space-2);
		margin-top: var(--space-1);
		padding: var(--space-3);
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-panel);
		background: var(--sheet);
		box-shadow: var(--shadow-panel);
	}

	.prefs-body.open {
		display: flex;
	}

	.prefs-body select {
		width: auto;
		min-height: var(--control-height-small);
		padding: 0 var(--space-2);
		font-size: var(--step--1);
	}

	.content {
		min-width: 0;
	}

	main {
		max-width: var(--page-width);
		padding: var(--space-5) var(--space-4) var(--space-7);
	}

	.strip {
		max-width: none;
		margin-bottom: var(--space-5);
	}

	footer {
		border-top: var(--rule-width) solid var(--rule);
		padding: var(--space-5) 0;
		color: var(--ink-soft);
		font-size: var(--step--1);
	}

	footer p {
		max-width: var(--page-width);
		padding: 0 var(--space-4);
	}

	/* ─── Side rail (64rem and up) ──────────────────────────────────────── */

	@media (min-width: 64rem) {
		.shell {
			display: grid;
			grid-template-columns: var(--rail-width) minmax(0, 1fr);
		}

		.masthead {
			display: flex;
			flex-direction: column;
			gap: var(--space-5);
			height: 100dvh;
			align-self: start;
			padding: var(--space-5) var(--space-3) var(--space-4);
			border-right: var(--rule-width) solid var(--rule);
			border-bottom: 0;
		}

		.wordmark {
			padding: 0 var(--space-3);
			font-size: 1.4rem;
		}

		nav {
			flex: 1;
			flex-direction: column;
			gap: 2px;
			margin: 0 calc(-1 * var(--space-1));
			padding: var(--space-1);
			overflow: hidden auto;
		}

		nav a {
			min-height: 2.5rem;
			padding: 0 var(--space-3);
			border-bottom: 0;
			border-radius: var(--radius-control);
			transition:
				background-color 120ms ease,
				color 120ms ease;
		}

		nav a:hover {
			background: var(--band);
		}

		nav a[aria-current='page'] {
			background: var(--accent-wash);
			color: var(--accent);
			font-weight: 650;
		}

		nav .icon {
			display: block;
		}

		nav a.featured {
			align-self: stretch;
			margin: 0 0 var(--space-3);
			padding: 0 var(--space-3);
			border-radius: var(--radius-control);
		}

		nav a.featured:hover {
			background: color-mix(in srgb, var(--accent) 88%, var(--ink));
		}

		nav a.featured[aria-current='page'] {
			background: var(--accent);
		}

		.tools {
			flex-direction: column;
			align-items: stretch;
			gap: var(--space-2);
			padding-top: var(--space-4);
			border-top: var(--rule-width) solid var(--rule);
		}

		.prefs-toggle {
			display: none;
		}

		.prefs-body {
			position: static;
			display: flex;
			margin: 0;
			padding: 0;
			border: 0;
			border-radius: 0;
			background: none;
			box-shadow: none;
		}

		.prefs-body select {
			flex: 1;
		}

		main {
			padding: var(--space-6) var(--space-6) var(--space-8);
		}

		footer p {
			padding: 0 var(--space-6);
		}
	}

	@media (max-width: 30rem) {
		.wordmark {
			font-size: 1.2rem;
		}

		nav a {
			padding-left: var(--space-2);
			padding-right: var(--space-2);
			font-size: 0.95rem;
		}
	}
</style>
