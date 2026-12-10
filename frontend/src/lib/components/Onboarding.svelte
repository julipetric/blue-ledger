<script>
	// An account with no book yet: choose how to start one. The server creates the book and
	// keeps it encrypted at rest.
	import { createBook, messagesOf } from '$lib/account.svelte.js';
	import { t, tm } from '$lib/i18n.svelte.js';
	import WelcomeArt from '$lib/components/art/WelcomeArt.svelte';

	let busy = $state(null);
	/** Raw messages of the failed step: catalog keys or server text. */
	let error = $state(null);

	/** @param {'demo' | 'empty'} seed */
	async function start(seed) {
		busy = seed;
		error = null;
		try {
			await createBook(seed);
		} catch (e) {
			error = messagesOf(e);
		} finally {
			busy = null;
		}
	}
</script>

<section class="panel" aria-labelledby="onboard-h">
	<WelcomeArt />
	<h2 id="onboard-h">{t('account.onboarding.title')}</h2>
	<p class="muted">{t('account.onboarding.text')}</p>
	<div class="actions">
		<button class="btn primary" type="button" disabled={busy !== null} onclick={() => start('demo')}>
			{busy === 'demo' ? t('account.onboarding.creating') : t('account.onboarding.demo')}
		</button>
		<button class="btn" type="button" disabled={busy !== null} onclick={() => start('empty')}>
			{busy === 'empty' ? t('account.onboarding.creating') : t('account.onboarding.empty')}
		</button>
	</div>
	{#if error}<p class="notice alert" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
</section>

<style>
	section {
		display: grid;
		gap: var(--space-4);
		max-width: 40rem;
		margin: 0 0 var(--space-5);
	}

	section :global(svg) {
		justify-self: center;
		max-width: 100%;
		height: auto;
	}

	section h2 {
		margin: 0;
	}

	section p {
		margin: 0;
	}
</style>
