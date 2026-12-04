<script>
	// Forgot password. The vault key is wrapped by a key only the password derives, so nobody
	// can recover the data; the only way forward is a new password and an empty vault.
	import { sendRecoveryEmail } from '$lib/auth.svelte.js';
	import { messagesOf } from '$lib/vault.svelte.js';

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
	<p>Your portfolio is encrypted with a key that only your password can open. Nobody can recover it, us included.</p>
</div>

<form class="card section" onsubmit={(e) => { e.preventDefault(); submit(); }} aria-labelledby="reset-h">
	<h2 id="reset-h">Reset and start over</h2>
	<p>
		We can email you a link to set a new password for this account. The encrypted portfolio stored under the old
		password is deleted and cannot be restored: you start again with an empty vault. If you have an encrypted
		backup file, you can import it afterwards with the password it was made with.
	</p>
	<div class="field">
		<label for="email">Email</label>
		<input id="email" type="email" autocomplete="email" required bind:value={email} />
	</div>
	<div class="actions">
		<button class="btn danger" type="submit" disabled={busy || !email || sent}>
			{busy ? 'Sending…' : 'Reset and start over'}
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
