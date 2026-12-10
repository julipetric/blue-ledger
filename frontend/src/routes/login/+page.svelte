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
	/** Which of the two forms the panel shows. */
	let mode = $state('signin');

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
		{#if !auth.ready}
			<Status state="loading" lines={3} />
		{:else if !auth.available}
			<h1 id="gate-h">{t('login.title')}</h1>
			<p class="notice" role="status">{t('login.unavailable')}</p>
		{:else}
			<header>
				<h1 id="gate-h">{mode === 'signin' ? t('login.title') : t('login.create.title')}</h1>
				<p>{t('login.intro')}</p>
			</header>

			<div class="segmented modes" role="group" aria-labelledby="gate-h">
				<button type="button" aria-pressed={mode === 'signin'} onclick={() => (mode = 'signin')}>
					{t('login.title')}
				</button>
				<button type="button" aria-pressed={mode === 'signup'} onclick={() => (mode = 'signup')}>
					{t('login.create.title')}
				</button>
			</div>

			{#if mode === 'signin'}
				<form onsubmit={(e) => { e.preventDefault(); submitSignIn(); }} aria-labelledby="gate-h">
					<div class="field">
						<label for="email">{t('login.email')}</label>
						<input id="email" type="email" autocomplete="email" required bind:value={email} />
					</div>
					<div class="field">
						<label for="password">{t('login.password')}</label>
						<input id="password" type="password" autocomplete="current-password" bind:value={password} />
					</div>
					{#if signInError}<p class="notice alert" role="alert">{text(signInError)}</p>{/if}
					<button class="btn primary wide" type="submit" disabled={busy !== null || !email || !password}>
						{busy === 'signin' ? t('login.signingIn') : t('login.signIn')}
					</button>
					<a class="forgot" href="/login/forgot">{t('login.forgotLink')}</a>
				</form>
			{:else}
				<form onsubmit={(e) => { e.preventDefault(); submitSignUp(); }} aria-labelledby="gate-h">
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
					{#if signUpError}<p class="notice alert" role="alert">{text(signUpError)}</p>{/if}
					{#if notice}<p class="notice ok" role="status">{t(notice)}</p>{/if}
					<button
						class="btn primary wide"
						type="submit"
						disabled={busy !== null || !newEmail || !newPassword || !confirm}
					>
						{busy === 'signup' ? t('login.create.creating') : t('login.create.button')}
					</button>
				</form>
			{/if}

			<section class="sandbox" aria-labelledby="sandbox-h">
				<h2 id="sandbox-h">{t('login.sandbox.title')}</h2>
				<p class="muted small">{t('login.sandbox.text')}</p>
				{#if sandboxError}<p class="notice alert" role="alert">{text(sandboxError)}</p>{/if}
				<button class="btn wide" type="button" disabled={busy !== null} onclick={sandbox}>
					{busy === 'sandbox' ? t('login.sandbox.opening') : t('login.sandbox.title')}
				</button>
			</section>
		{/if}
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

	.modes {
		display: grid;
	}

	.modes button {
		min-height: 2.5rem;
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

	.forgot {
		justify-self: center;
		padding: var(--space-2);
		font-size: var(--step--1);
	}

	.sandbox {
		display: grid;
		gap: var(--space-3);
		padding-top: var(--space-5);
		border-top: var(--rule-width) solid var(--rule);
	}

	.sandbox h2 {
		font-family: var(--font-ui);
		font-size: var(--step-0);
		font-weight: 650;
		letter-spacing: 0;
	}
</style>
