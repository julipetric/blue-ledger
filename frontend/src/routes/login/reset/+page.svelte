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
			<h1>{t('login.reset.title')}</h1>
			{#if auth.ready && auth.session && auth.recovery}<p>{auth.session.user.email}</p>{/if}
		</header>

		{#if !auth.ready}
			<Status state="loading" lines={3} />
		{:else if !auth.session || !auth.recovery}
			{@const [before, after] = t('login.reset.invalid', { link: LINK }).split(LINK)}
			<p class="notice alert" role="alert">
				{before}<a href="/login/forgot">{t('login.reset.requestNew')}</a>{after}
			</p>
		{:else}
			<form onsubmit={(e) => { e.preventDefault(); submit(); }} aria-label={t('login.reset.title')}>
				<div class="field">
					<label for="new-password">{t('login.reset.newPassword')}</label>
					<input id="new-password" type="password" autocomplete="new-password" minlength={MIN_PASSWORD_LENGTH} required aria-describedby="new-hint" bind:value={password} />
					<p class="muted small" id="new-hint">{t('login.passwordHint', { min: MIN_PASSWORD_LENGTH })}</p>
				</div>
				<div class="field">
					<label for="new-confirm">{t('login.reset.repeat')}</label>
					<input id="new-confirm" type="password" autocomplete="new-password" required bind:value={confirm} />
				</div>
				{#if error}<p class="notice alert" role="alert">{text(error)}</p>{/if}
				<button class="btn primary wide" type="submit" disabled={busy || !password || !confirm}>
					{busy ? t('login.reset.saving') : t('login.reset.save')}
				</button>
			</form>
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
</style>
