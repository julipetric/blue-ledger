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

<div class="page-head">
	<h1>{t('login.forgot.title')}</h1>
	<p>{t('login.forgot.intro')}</p>
</div>

<form class="card section" onsubmit={(e) => { e.preventDefault(); submit(); }} aria-labelledby="reset-h">
	<h2 id="reset-h">{t('login.forgot.heading')}</h2>
	<div class="field">
		<label for="email">{t('login.email')}</label>
		<input id="email" type="email" autocomplete="email" required bind:value={email} />
	</div>
	<div class="actions">
		<button class="btn primary" type="submit" disabled={busy || !email || sent}>
			{busy ? t('login.forgot.sending') : t('login.forgot.send')}
		</button>
		<a href="/login">{t('login.forgot.back')}</a>
	</div>
	{#if sent}
		<p class="notice ok" role="status">{t('login.forgot.sent')}</p>
	{/if}
	{#if error}<p class="notice alert" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
</form>

<style>
	form {
		display: grid;
		gap: var(--space-4);
		max-width: 36rem;
	}
</style>
