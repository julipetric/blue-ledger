<script>
	// Shown when the session has the password but not yet the code of the user's authenticator
	// app. The account is not read until the code is entered; the server refuses the token
	// before that.
	import { auth, signOut, verifyCode, messagesOf } from '$lib/auth.svelte.js';
	import { t, tm } from '$lib/i18n.svelte.js';

	let code = $state('');
	let busy = $state(false);
	/** Raw messages of the failed step: catalog keys or server text. */
	let error = $state(null);

	async function submit() {
		busy = true;
		error = null;
		try {
			await verifyCode(code);
			code = '';
		} catch (e) {
			error = messagesOf(e);
		} finally {
			busy = false;
		}
	}

	async function leave() {
		busy = true;
		error = null;
		try {
			await signOut('local');
		} catch (e) {
			error = messagesOf(e);
		} finally {
			busy = false;
		}
	}
</script>

<section class="card" aria-labelledby="code-h">
	<h1 id="code-h">{t('account.factor.title')}</h1>
	<p class="muted">
		{t('account.factor.text', { who: auth.session?.user?.email ?? t('account.factor.thisAccount') })}
	</p>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			submit();
		}}
	>
		<div class="field">
			<label for="totp-code">{t('account.factor.code')}</label>
			<input
				id="totp-code"
				type="text"
				inputmode="numeric"
				autocomplete="one-time-code"
				maxlength="6"
				pattern="[0-9]*"
				required
				bind:value={code}
			/>
		</div>
		<div class="actions">
			<button class="btn primary" type="submit" disabled={busy || code.trim().length !== 6}>
				{busy ? t('account.factor.checking') : t('account.factor.continue')}
			</button>
			<button class="btn" type="button" disabled={busy} onclick={leave}>{t('account.factor.signOut')}</button>
		</div>
		{#if error}<p class="notice alert" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
	</form>
</section>

<style>
	section {
		display: grid;
		gap: var(--space-4);
		max-width: 28rem;
		margin: var(--space-6) auto;
	}

	form {
		display: grid;
		gap: var(--space-4);
	}
</style>
