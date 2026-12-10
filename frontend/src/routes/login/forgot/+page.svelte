<script>
	// Forgot password: email a link that opens the page where a new password is set.
	import { sendRecoveryEmail } from '$lib/auth.svelte.js';
	import { messagesOf } from '$lib/account.svelte.js';
	import { t, tm } from '$lib/i18n.svelte.js';

	let email = $state('');
	let busy = $state(false);
	/** Raw messages of the failed request: catalog keys or server text. */
	let error = $state(null);
	let sent = $state(false);

	async function submit() {
		busy = true;
		error = null;
		try {
			await sendRecoveryEmail(email);
			sent = true;
		} catch (e) {
			error = messagesOf(e);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t('login.forgot.pageTitle')}</title>
</svelte:head>

<div class="gate">
	<a class="mark" href="/">
		<svg viewBox="0 0 32 32" aria-hidden="true">
			<rect width="32" height="32" rx="7" />
			<path class="ruling" d="M6 11h20M6 16h20M6 21h20" />
			<path class="margin" d="M11 6v20" />
		</svg>
		Blue Ledger
	</a>

	<div class="panel sheet">
		<header>
			<h1 id="reset-h">{t('login.forgot.title')}</h1>
			<p>{t('login.forgot.intro')}</p>
		</header>

		<form onsubmit={(e) => { e.preventDefault(); submit(); }} aria-label={t('login.forgot.heading')}>
			<div class="field">
				<label for="email">{t('login.email')}</label>
				<input id="email" type="email" autocomplete="email" required bind:value={email} />
			</div>
			{#if sent}
				<p class="notice ok" role="status">{t('login.forgot.sent')}</p>
			{/if}
			{#if error}<p class="notice alert" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
			<button class="btn primary wide" type="submit" disabled={busy || !email || sent}>
				{busy ? t('login.forgot.sending') : t('login.forgot.send')}
			</button>
			<a class="back" href="/login">{t('login.forgot.back')}</a>
		</form>
	</div>
</div>

<style>
	/* The sign-in pages are the one place where content is centred on the paper: a single column
	   with the wordmark above one panel. */
	.gate {
		display: grid;
		justify-items: center;
		gap: var(--space-5);
		max-width: 26rem;
		margin: var(--space-4) auto 0;
	}

	.mark {
		display: inline-flex;
		align-items: center;
		gap: var(--space-3);
		color: var(--ink);
		font-family: var(--font-display);
		font-size: var(--step-2);
		font-weight: 600;
		letter-spacing: -0.015em;
		text-decoration: none;
	}

	.mark svg {
		width: 2.5rem;
		height: 2.5rem;
	}

	.mark rect {
		fill: var(--brand);
	}

	.mark .ruling {
		stroke: var(--brand-ruling);
		stroke-width: 1.6;
		opacity: 0.8;
	}

	.mark .margin {
		stroke: var(--brand-margin);
		stroke-width: 1.6;
	}

	.sheet {
		display: grid;
		gap: var(--space-5);
		width: 100%;
		margin: 0;
	}

	header p {
		margin-top: var(--space-2);
		color: var(--ink-soft);
	}

	form {
		display: grid;
		gap: var(--space-4);
	}

	/* Touch targets are at least 44px tall. */
	form input,
	.wide {
		min-height: 2.75rem;
	}

	.wide {
		width: 100%;
	}

	.back {
		justify-self: center;
		padding: var(--space-2);
		font-size: var(--step--1);
	}
</style>
