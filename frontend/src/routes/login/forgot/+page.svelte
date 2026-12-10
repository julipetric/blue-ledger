<script>
	// Forgot password: email a link that opens the page where a new password is set.
	import { sendRecoveryEmail } from '$lib/auth.svelte.js';
	import { messagesOf } from '$lib/account.svelte.js';

	let email = $state('');
	let busy = $state(false);
	let error = $state(null);
	let sent = $state(false);

	async function submit() {
		busy = true;
		error = null;
		try {
			await sendRecoveryEmail(email);
			sent = true;
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>Forgot password | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Forgot your password?</h1>
	<p>We email you a link to choose a new one. Your portfolio is not touched.</p>
</div>

<form class="card section" onsubmit={(e) => { e.preventDefault(); submit(); }} aria-labelledby="reset-h">
	<h2 id="reset-h">Reset your password</h2>
	<div class="field">
		<label for="email">Email</label>
		<input id="email" type="email" autocomplete="email" required bind:value={email} />
	</div>
	<div class="actions">
		<button class="btn primary" type="submit" disabled={busy || !email || sent}>
			{busy ? 'Sending…' : 'Send the link'}
		</button>
		<a href="/login">Back to sign in</a>
	</div>
	{#if sent}
		<p class="notice ok" role="status">If that address has an account, a reset link is on its way.</p>
	{/if}
	{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
</form>

<style>
	form {
		display: grid;
		gap: var(--space-4);
		max-width: 36rem;
	}
</style>
