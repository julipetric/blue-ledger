<script>
	// The page a password-recovery link opens. Only the recovery session it creates proves the
	// email, so the form is offered to that session alone.
	import { goto } from '$app/navigation';
	import {
		auth,
		initAuth,
		updatePassword,
		MIN_PASSWORD_LENGTH
	} from '$lib/auth.svelte.js';
	import { messagesOf } from '$lib/account.svelte.js';
	import Status from '$lib/components/Status.svelte';
	import { t, tm } from '$lib/i18n.svelte.js';

	/** Text of a recorded error: server messages (catalog keys or raw text) or a `{key, params}` of this page. */
	const text = (err) => (Array.isArray(err) ? err.map((m) => tm(m)).join(' ') : t(err.key, err.params));

	// Marks where a link goes inside a translated sentence, so each language orders the link itself.
	const LINK = '\u0000';

	let password = $state('');
	let confirm = $state('');
	let busy = $state(false);
	let error = $state(null);

	$effect(() => {
		initAuth();
	});

	let mismatch = $derived(confirm !== '' && password !== confirm);

	async function submit() {
		error = null;
		if (password.length < MIN_PASSWORD_LENGTH) {
			return void (error = { key: 'login.passwordShort', params: { min: MIN_PASSWORD_LENGTH } });
		}
		if (mismatch) return void (error = { key: 'login.passwordsDiffer' });
		busy = true;
		try {
			await updatePassword(password, { tolerateSame: true });
			password = confirm = '';
			auth.recovery = false;
			goto('/');
		} catch (e) {
			error = messagesOf(e);
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>{t('login.reset.pageTitle')}</title>
</svelte:head>

<div class="page-head">
	<h1>{t('login.reset.title')}</h1>
</div>

{#if !auth.ready}
	<Status state="loading" lines={3} />
{:else if !auth.session || !auth.recovery}
	{@const [before, after] = t('login.reset.invalid', { link: LINK }).split(LINK)}
	<p class="notice section" role="alert">
		{before}<a href="/login/forgot">{t('login.reset.requestNew')}</a>{after}
	</p>
{:else}
	<form class="card section" onsubmit={(e) => { e.preventDefault(); submit(); }} aria-labelledby="new-h">
		<h2 id="new-h">{auth.session.user.email}</h2>
		<div class="field">
			<label for="new-password">{t('login.reset.newPassword')}</label>
			<input id="new-password" type="password" autocomplete="new-password" minlength={MIN_PASSWORD_LENGTH} required aria-describedby="new-hint" bind:value={password} />
			<p class="muted small" id="new-hint">{t('login.passwordHint', { min: MIN_PASSWORD_LENGTH })}</p>
		</div>
		<div class="field">
			<label for="new-confirm">{t('login.reset.repeat')}</label>
			<input id="new-confirm" type="password" autocomplete="new-password" required bind:value={confirm} />
		</div>
		<div class="actions">
			<button class="btn primary" type="submit" disabled={busy || !password || !confirm}>
				{busy ? t('login.reset.saving') : t('login.reset.save')}
			</button>
		</div>
		{#if error}<p class="notice alert" role="alert">{text(error)}</p>{/if}
	</form>
{/if}

<style>
	form {
		display: grid;
		gap: var(--space-4);
		max-width: 36rem;
	}
</style>
