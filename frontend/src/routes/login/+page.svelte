<script>
	// Sign in, create an account, or open a sandbox. Errors appear next to the form that caused
	// them.
	import { goto } from '$app/navigation';
	import {
		auth,
		isSandbox,
		isSignedIn,
		initAuth,
		signIn,
		signUp,
		MIN_PASSWORD_LENGTH
	} from '$lib/auth.svelte.js';
	import { startSandbox, messagesOf } from '$lib/account.svelte.js';
	import { leavesLogin } from '$lib/login.js';
	import Status from '$lib/components/Status.svelte';
	import { t, tm } from '$lib/i18n.svelte.js';

	/** Text of a recorded error: server messages (catalog keys or raw text) or a `{key, params}` of this page. */
	const text = (err) => (Array.isArray(err) ? err.map((m) => tm(m)).join(' ') : t(err.key, err.params));

	let email = $state('');
	let password = $state('');
	let newEmail = $state('');
	let newPassword = $state('');
	let confirm = $state('');
	let busy = $state(null);
	let signInError = $state(null);
	let signUpError = $state(null);
	let sandboxError = $state(null);
	/** Catalog key of the notice shown after creating an account. */
	let notice = $state(null);

	$effect(() => {
		initAuth();
	});

	$effect(() => {
		// An expired session still counts as signed in until a new one replaces it, so the form
		// stays reachable from the "Sign in again" link, and a sandbox stays so its owner can
		// create an account. A failure after the sign-in service accepted the credentials keeps
		// the form and its message on screen so the person can retry.
		const page = {
			ready: auth.ready,
			signedIn: isSignedIn(),
			sandbox: isSandbox(),
			expired: auth.expired,
			busy: busy !== null,
			error: !!(signInError || signUpError || sandboxError)
		};
		if (leavesLogin(page)) goto('/');
	});

	let mismatch = $derived(confirm !== '' && newPassword !== confirm);

	async function submitSignIn() {
		busy = 'signin';
		signInError = null;
		try {
			await signIn(email, password);
			password = '';
			goto('/');
		} catch (e) {
			signInError = messagesOf(e);
		} finally {
			busy = null;
		}
	}

	async function submitSignUp() {
		signUpError = null;
		notice = null;
		if (newPassword.length < MIN_PASSWORD_LENGTH) {
			return void (signUpError = { key: 'login.passwordShort', params: { min: MIN_PASSWORD_LENGTH } });
		}
		if (mismatch) return void (signUpError = { key: 'login.passwordsDiffer' });
		busy = 'signup';
		try {
			const { needsConfirmation } = await signUp(newEmail, newPassword);
			newPassword = confirm = '';
			if (needsConfirmation) notice = 'login.create.confirmEmail';
			else goto('/');
		} catch (e) {
			signUpError = messagesOf(e);
		} finally {
			busy = null;
		}
	}

	async function sandbox() {
		busy = 'sandbox';
		sandboxError = null;
		try {
			await startSandbox();
			goto('/');
		} catch (e) {
			sandboxError = messagesOf(e);
		} finally {
			busy = null;
		}
	}
</script>

<svelte:head>
	<title>{t('login.pageTitle')}</title>
</svelte:head>

<div class="page-head">
	<h1>{t('login.title')}</h1>
	<p>{t('login.intro')}</p>
</div>

{#if !auth.ready}
	<Status state="loading" lines={3} />
{:else}
	<div class="columns section">
		{#if auth.available}
			<form class="card" onsubmit={(e) => { e.preventDefault(); submitSignIn(); }} aria-labelledby="signin-h">
				<h2 id="signin-h">{t('login.title')}</h2>
				<div class="field">
					<label for="email">{t('login.email')}</label>
					<input id="email" type="email" autocomplete="email" required bind:value={email} />
				</div>
				<div class="field">
					<label for="password">{t('login.password')}</label>
					<input id="password" type="password" autocomplete="current-password" bind:value={password} />
				</div>
				<div class="actions">
					<button class="btn primary" type="submit" disabled={busy !== null || !email || !password}>
						{busy === 'signin' ? t('login.signingIn') : t('login.signIn')}
					</button>
					<a class="small" href="/login/forgot">{t('login.forgotLink')}</a>
				</div>
				{#if signInError}<p class="notice alert" role="alert">{text(signInError)}</p>{/if}
			</form>

			<form class="card" onsubmit={(e) => { e.preventDefault(); submitSignUp(); }} aria-labelledby="signup-h">
				<h2 id="signup-h">{t('login.create.title')}</h2>
				<div class="field">
					<label for="su-email">{t('login.email')}</label>
					<input id="su-email" type="email" autocomplete="email" required bind:value={newEmail} />
				</div>
				<div class="field">
					<label for="su-password">{t('login.password')}</label>
					<input id="su-password" type="password" autocomplete="new-password" minlength={MIN_PASSWORD_LENGTH} aria-describedby="su-hint" bind:value={newPassword} />
					<p class="muted small" id="su-hint">{t('login.passwordHint', { min: MIN_PASSWORD_LENGTH })}</p>
				</div>
				<div class="field">
					<label for="su-confirm">{t('login.passwordRepeat')}</label>
					<input id="su-confirm" type="password" autocomplete="new-password" bind:value={confirm} />
				</div>
				<p class="muted small">
					{t('login.create.note')}
					<a href="/privacy">{t('login.create.privacy')}</a>
				</p>
				<div class="actions">
					<button
						class="btn primary"
						type="submit"
						disabled={busy !== null || !newEmail || !newPassword || !confirm}
					>
						{busy === 'signup' ? t('login.create.creating') : t('login.create.button')}
					</button>
				</div>
				{#if signUpError}<p class="notice alert" role="alert">{text(signUpError)}</p>{/if}
				{#if notice}<p class="notice ok" role="status">{t(notice)}</p>{/if}
			</form>

			<section class="card" aria-labelledby="sandbox-h">
				<h2 id="sandbox-h">{t('login.sandbox.title')}</h2>
				<p class="muted">{t('login.sandbox.text')}</p>
				<div>
					<button class="btn" type="button" disabled={busy !== null} onclick={sandbox}>
						{busy === 'sandbox' ? t('login.sandbox.opening') : t('login.sandbox.title')}
					</button>
				</div>
				{#if sandboxError}<p class="notice alert" role="alert">{text(sandboxError)}</p>{/if}
			</section>
		{:else}
			<p class="notice" role="status">{t('login.unavailable')}</p>
		{/if}
	</div>
{/if}

<style>
	.columns {
		display: grid;
		gap: var(--space-5);
		align-items: start;
	}

	@media (min-width: 52rem) {
		.columns {
			grid-template-columns: 1fr 1fr;
		}

		.columns > section {
			grid-column: 1 / -1;
		}
	}

	form,
	section {
		display: grid;
		gap: var(--space-4);
	}
</style>
