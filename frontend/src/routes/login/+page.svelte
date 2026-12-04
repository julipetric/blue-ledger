<script>
	// Sign in or create an account with an email and password, receive a magic link, or try the
	// app as a guest. Errors from the sign-in service appear next to the form that caused them.
	import { goto } from '$app/navigation';
	import { auth, isSignedIn, initAuth, signInWithPassword, signUp, signInWithOtp, signInAnonymously } from '$lib/auth.svelte.js';
	import Status from '$lib/components/Status.svelte';

	let email = $state('');
	let password = $state('');
	let busy = $state(null);
	let error = $state(null);
	let notice = $state(null);

	$effect(() => {
		initAuth();
	});

	$effect(() => {
		// An expired session still counts as signed in until a new one replaces it, so the form
		// stays reachable from the "Sign in again" link.
		if (isSignedIn() && !auth.expired) goto('/');
	});

	/**
	 * @param {string} what - which button is working
	 * @param {() => Promise<string | void>} action - resolves to a message to show, if any
	 */
	async function run(what, action) {
		busy = what;
		error = null;
		notice = null;
		try {
			notice = (await action()) ?? null;
		} catch (e) {
			error = e.message;
		} finally {
			busy = null;
		}
	}

	const signIn = () => run('signin', () => signInWithPassword(email, password));
	const signUpNow = () =>
		run('signup', async () => {
			const { needsConfirmation } = await signUp(email, password);
			if (needsConfirmation) return 'Account created. Check your email to confirm it, then sign in.';
		});
	const magicLink = () =>
		run('link', async () => {
			if (!email) throw new Error('Enter your email address first.');
			await signInWithOtp(email);
			return 'Check your email for the sign-in link.';
		});
	const guest = () => run('guest', () => signInAnonymously());
</script>

<svelte:head>
	<title>Sign in | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Sign in</h1>
	<p>Keep your own portfolio, settings and journal. Everything on the other pages works without an account.</p>
</div>

{#if !auth.ready}
	<Status state="loading" lines={3} />
{:else if !auth.available}
	<p class="notice section" role="status">Accounts are not available on this server. The demo works without one.</p>
{:else}
	<div class="columns section">
		<form class="card" onsubmit={(e) => { e.preventDefault(); signIn(); }} aria-labelledby="form-h">
			<h2 id="form-h">Email and password</h2>
			<div class="field">
				<label for="email">Email</label>
				<input id="email" type="email" autocomplete="email" required bind:value={email} />
			</div>
			<div class="field">
				<label for="password">Password</label>
				<input id="password" type="password" autocomplete="current-password" minlength="6" bind:value={password} />
			</div>
			<div class="actions">
				<button class="btn primary" type="submit" disabled={busy !== null || !email || !password}>
					{busy === 'signin' ? 'Signing in…' : 'Sign in'}
				</button>
				<button class="btn" type="button" disabled={busy !== null || !email || !password} onclick={signUpNow}>
					{busy === 'signup' ? 'Creating account…' : 'Create account'}
				</button>
			</div>
			<div class="actions">
				<button class="btn small" type="button" disabled={busy !== null} onclick={magicLink}>
					{busy === 'link' ? 'Sending…' : 'Email me a sign-in link'}
				</button>
				<span class="muted small">Uses the address above; no password needed.</span>
			</div>
			{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
			{#if notice}<p class="notice ok" role="status">{notice}</p>{/if}
		</form>

		<section class="card" aria-labelledby="guest-h">
			<h2 id="guest-h">Just looking</h2>
			<p class="muted">
				Try it as a guest with no email. You get a portfolio of your own to edit; guest data may be deleted
				at any time.
			</p>
			<div>
				<button class="btn" type="button" disabled={busy !== null} onclick={guest}>
					{busy === 'guest' ? 'Starting…' : 'Try it as a guest'}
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
			grid-template-columns: 3fr 2fr;
		}
	}

	form,
	section {
		display: grid;
		gap: var(--space-4);
	}
</style>
