<script>
	// Floating entry to the assistant, shown on every page except the assistant itself and the
	// sign-in pages. It appears only where the assistant page is usable: the server offers the
	// assistant and the person is signed in with a book open. On narrow screens it shrinks to
	// the icon, which keeps its accessible name.
	import { page } from '$app/state';
	import { auth, isSignedIn } from '$lib/auth.svelte.js';
	import { account } from '$lib/account.svelte.js';
	import { t } from '$lib/i18n.svelte.js';

	let shown = $derived(
		auth.assistant &&
			isSignedIn() &&
			!auth.needsCode &&
			!!account.book &&
			!page.url.pathname.startsWith('/assistant') &&
			!page.url.pathname.startsWith('/login')
	);
</script>

{#if shown}
	<a class="launcher" href="/assistant" aria-label={t('spotlight.launcher')}>
		<svg viewBox="0 0 24 24" aria-hidden="true">
			<path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
			<path d="M19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" />
		</svg>
		<span class="text">{t('spotlight.launcher')}</span>
	</a>
{/if}

<style>
	.launcher {
		position: fixed;
		right: max(var(--space-4), env(safe-area-inset-right));
		bottom: max(var(--space-4), env(safe-area-inset-bottom));
		z-index: 20;
		display: inline-flex;
		align-items: center;
		justify-content: center;
		gap: var(--space-2);
		min-width: 3rem;
		min-height: 3rem;
		padding: 0 var(--space-4);
		border: var(--rule-width) solid var(--accent);
		border-radius: 999px;
		background: var(--accent);
		color: var(--sheet);
		font-weight: 600;
		text-decoration: none;
		box-shadow: 0 2px 10px rgb(0 0 0 / 0.25);
		animation: launcher-in 0.3s ease-out both;
	}

	.launcher:hover {
		color: var(--sheet);
		filter: brightness(1.08);
	}

	.launcher:focus-visible {
		outline: 3px solid var(--ink);
		outline-offset: 2px;
	}

	svg {
		width: 1.25rem;
		height: 1.25rem;
		fill: currentColor;
		flex: none;
	}

	@keyframes launcher-in {
		from {
			opacity: 0;
			transform: translateY(0.5rem);
		}
	}

	@media (max-width: 40rem) {
		.launcher {
			width: 3rem;
			padding: 0;
		}

		.text {
			position: absolute;
			width: 1px;
			height: 1px;
			overflow: hidden;
			clip-path: inset(50%);
			white-space: nowrap;
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.launcher {
			animation: none;
		}
	}
</style>
