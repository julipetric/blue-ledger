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
		passwordProblem,
		MIN_PASSWORD_LENGTH,
		PASSWORD_HINT
	} from '$lib/auth.svelte.js';
	import { startSandbox, messagesOf } from '$lib/account.svelte.js';
	import { leavesLogin } from '$lib/login.js';
	import Status from '$lib/components/Status.svelte';

	let email = $state('');
	let password = $state('');
	let newEmail = $state('');
	let newPassword = $state('');
	let confirm = $state('');
	let busy = $state(null);
	let signInError = $state(null);
	let signUpError = $state(null);
	let sandboxError = $state(null);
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
			signInError = messagesOf(e).join(' ');
		} finally {
			busy = null;
		}
	}

	async function submitSignUp() {
		signUpError = null;
		notice = null;
		const problem = passwordProblem(newPassword);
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

	async function sandbox() {
		busy = 'sandbox';
		sandboxError = null;
		try {
			await startSandbox();
			goto('/');
		} catch (e) {
			sandboxError = messagesOf(e).join(' ');
		} finally {
			busy = null;
		}
	}
</script>

<svelte:head>
	<title>Sign in | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Sign in</h1>
	<p>Keep your own portfolio and ask the assistant about it. Everything on the other pages works without an account.</p>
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
					<input id="password" type="password" autocomplete="current-password" bind:value={password} />
				</div>
				<div class="actions">
					<button class="btn primary" type="submit" disabled={busy !== null || !email || !password}>
						{busy === 'signin' ? 'Signing in…' : 'Sign in'}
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
					<input id="su-password" type="password" autocomplete="new-password" minlength={MIN_PASSWORD_LENGTH} aria-describedby="su-hint" bind:value={newPassword} />
					<p class="muted small" id="su-hint">{PASSWORD_HINT}</p>
				</div>
				<div class="field">
					<label for="su-confirm">Repeat the password</label>
					<input id="su-confirm" type="password" autocomplete="new-password" bind:value={confirm} />
				</div>
				<p class="muted small">
					Your portfolio is stored encrypted on the server, which reads it to compute your pages. You can add a second
					factor in the settings once you are signed in.
					<a href="/privacy">Privacy</a>
				</p>
				<div class="actions">
					<button
						class="btn primary"
						type="submit"
						disabled={busy !== null || !newEmail || !newPassword || !confirm}
					>
						{busy === 'signup' ? 'Creating account…' : 'Create account'}
					</button>
				</div>
				{#if signUpError}<p class="notice alert" role="alert">{signUpError}</p>{/if}
				{#if notice}<p class="notice ok" role="status">{notice}</p>{/if}
			</form>

			<section class="card" aria-labelledby="sandbox-h">
				<h2 id="sandbox-h">Try it without an account</h2>
				<p class="muted">
					Open a sandbox: a temporary portfolio with the demo data that you can edit and ask the assistant about. It is
					deleted 7 days after you last use it, and signing out leaves it behind.
				</p>
				<div>
					<button class="btn" type="button" disabled={busy !== null} onclick={sandbox}>
						{busy === 'sandbox' ? 'Opening…' : 'Try it without an account'}
					</button>
				</div>
				{#if sandboxError}<p class="notice alert" role="alert">{sandboxError}</p>{/if}
			</section>
		{:else}
			<p class="notice" role="status">Accounts are not available on this server. The demo works without one.</p>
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
