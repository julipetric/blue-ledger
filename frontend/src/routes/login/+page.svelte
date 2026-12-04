<script>
	// Sign in, create an account, or try the app as a guest. The password is turned into keys in
	// this browser (crypto.js); only a derived secret is sent to the sign-in service. Errors
	// appear next to the form that caused them.
	import { goto } from '$app/navigation';
	import { auth, isSignedIn, initAuth, WRONG_CREDENTIALS } from '$lib/auth.svelte.js';
	import { vault, initVault, signIn, signUp, startGuest, warmEngine, messagesOf } from '$lib/vault.svelte.js';
	import { passwordProblem, MIN_LENGTH, PASSWORD_HINT } from '$lib/password.js';
	import Status from '$lib/components/Status.svelte';

	let email = $state('');
	let password = $state('');
	let newEmail = $state('');
	let newPassword = $state('');
	let confirm = $state('');
	let acknowledged = $state(false);
	let busy = $state(null);
	let signInError = $state(null);
	let signUpError = $state(null);
	let notice = $state(null);

	$effect(() => {
		initAuth();
		initVault();
	});

	$effect(() => {
		// An expired session still counts as signed in until a new one replaces it, so the form
		// stays reachable from the "Sign in again" link. A failure after the sign-in service accepted the
		// credentials (the account could not be read, say) keeps the form and its message on screen so
		// the person can retry.
		if (vault.ready && isSignedIn() && !auth.expired && busy === null && !signInError && !signUpError) goto('/');
	});

	let mismatch = $derived(confirm !== '' && newPassword !== confirm);
	let guestWaiting = $derived(vault.mode === 'guest' && vault.hasBook);

	async function submitSignIn() {
		busy = 'signin';
		signInError = null;
		try {
			await signIn(email, password);
			password = '';
			goto('/');
		} catch (e) {
			signInError = messagesOf(e).join(' ');
		} finally {
			busy = null;
		}
	}

	async function submitSignUp() {
		signUpError = null;
		notice = null;
		const problem = passwordProblem(newPassword, newEmail);
		if (problem) return void (signUpError = problem);
		if (mismatch) return void (signUpError = 'The passwords do not match.');
		busy = 'signup';
		try {
			const { needsConfirmation } = await signUp(newEmail, newPassword);
			newPassword = confirm = '';
			if (needsConfirmation) notice = 'Account created. Check your email to confirm it, then sign in.';
			else goto('/');
		} catch (e) {
			signUpError = messagesOf(e).join(' ');
		} finally {
			busy = null;
		}
	}

	function guest() {
		startGuest();
		goto('/');
	}
</script>

<svelte:head>
	<title>Sign in | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Sign in</h1>
	<p>Keep your own portfolio, encrypted so only you can read it. Everything on the other pages works without an account.</p>
</div>

{#if !auth.ready}
	<Status state="loading" lines={3} />
{:else}
	<div class="columns section">
		{#if auth.available}
			<form class="card" onsubmit={(e) => { e.preventDefault(); submitSignIn(); }} aria-labelledby="signin-h">
				<h2 id="signin-h">Sign in</h2>
				<div class="field">
					<label for="email">Email</label>
					<input id="email" type="email" autocomplete="email" required bind:value={email} />
				</div>
				<div class="field">
					<label for="password">Password</label>
					<input id="password" type="password" autocomplete="current-password" onfocus={warmEngine} bind:value={password} />
				</div>
				<div class="actions">
					<button class="btn primary" type="submit" disabled={busy !== null || !email || !password}>
						{busy === 'signin' ? (vault.stage ? `${vault.stage}…` : 'Signing in…') : 'Sign in'}
					</button>
					<a class="small" href="/login/forgot">Forgot password?</a>
				</div>
				{#if signInError}<p class="notice alert" role="alert">{signInError}</p>{/if}
			</form>

			<form class="card" onsubmit={(e) => { e.preventDefault(); submitSignUp(); }} aria-labelledby="signup-h">
				<h2 id="signup-h">Create an account</h2>
				<div class="field">
					<label for="su-email">Email</label>
					<input id="su-email" type="email" autocomplete="email" required bind:value={newEmail} />
				</div>
				<div class="field">
					<label for="su-password">Password</label>
					<input id="su-password" type="password" autocomplete="new-password" minlength={MIN_LENGTH} aria-describedby="su-hint" onfocus={warmEngine} bind:value={newPassword} />
					<p class="muted small" id="su-hint">{PASSWORD_HINT}</p>
				</div>
				<div class="field">
					<label for="su-confirm">Repeat the password</label>
					<input id="su-confirm" type="password" autocomplete="new-password" bind:value={confirm} />
				</div>
				<p class="notice" id="su-notice">
					Your data is encrypted with your password before it leaves this browser. We cannot read it or reset it: if you
					forget your password, your portfolio cannot be recovered.
					<a href="/privacy">How this works</a>
				</p>
				<label class="check">
					<input id="su-ack" type="checkbox" required aria-describedby="su-notice" bind:checked={acknowledged} />
					I understand that a forgotten password cannot be recovered.
				</label>
				{#if guestWaiting}
					<p class="muted small">Your guest portfolio from this browser is encrypted and moved into the new account.</p>
				{/if}
				<div class="actions">
					<button
						class="btn primary"
						type="submit"
						disabled={busy !== null || !newEmail || !newPassword || !confirm || !acknowledged}
					>
						{busy === 'signup' ? (vault.stage ? `${vault.stage}…` : 'Creating account…') : 'Create account'}
					</button>
				</div>
				{#if signUpError}<p class="notice alert" role="alert">{signUpError}</p>{/if}
				{#if notice}<p class="notice ok" role="status">{notice}</p>{/if}
			</form>
		{:else}
			<p class="notice" role="status">Accounts are not available on this server. The demo and the guest portfolio work without one.</p>
		{/if}

		<section class="card" aria-labelledby="guest-h">
			<h2 id="guest-h">Try it without an account</h2>
			<p class="muted">
				Get a portfolio of your own to edit. It is stored only in this browser: nothing is sent to the server, and
				clearing this site's data deletes it.
			</p>
			<div>
				<button class="btn" type="button" disabled={busy !== null} onclick={guest}>
					{guestWaiting ? 'Open my guest portfolio' : 'Try it without an account'}
				</button>
			</div>
		</section>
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

	.check {
		display: flex;
		gap: var(--space-2);
		align-items: flex-start;
		font-size: var(--step--1);
	}

	.check input {
		margin-top: 0.2em;
	}
</style>
