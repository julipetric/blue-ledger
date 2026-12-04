<script>
	// The page a password-recovery link opens. Only the recovery session it creates proves the
	// email, so the form is offered to that session alone; the new password derives new keys,
	// replaces the old (unreadable) vault and opens an empty one.
	import { goto } from '$app/navigation';
	import { auth, initAuth } from '$lib/auth.svelte.js';
	import { vault, initVault, restartVault, warmEngine, messagesOf } from '$lib/vault.svelte.js';
	import { passwordProblem, MIN_LENGTH, PASSWORD_HINT } from '$lib/password.js';
	import Status from '$lib/components/Status.svelte';

	let password = $state('');
	let confirm = $state('');
	let busy = $state(false);
	let error = $state(null);

	$effect(() => {
		initAuth();
		initVault();
	});

	let mismatch = $derived(confirm !== '' && password !== confirm);

	async function submit() {
		error = null;
		const problem = passwordProblem(password, auth.session?.user?.email);
		if (problem) return void (error = problem);
		if (mismatch) return void (error = 'The passwords do not match.');
		busy = true;
		try {
			await restartVault(password);
			password = confirm = '';
			goto('/');
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			busy = false;
		}
	}
</script>

<svelte:head>
	<title>Set a new password | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Set a new password</h1>
</div>

{#if !auth.ready || !vault.ready}
	<Status state="loading" lines={3} />
{:else if !auth.session || !auth.recovery}
	<p class="notice section" role="alert">
		Open the link from the reset email to set a new password. If it is invalid or has expired,
		<a href="/login/forgot">request a new one.</a>
	</p>
{:else}
	<form class="card section" onsubmit={(e) => { e.preventDefault(); submit(); }} aria-labelledby="new-h">
		<h2 id="new-h">{auth.session.user.email}</h2>
		<p class="notice alert">
			The old portfolio was encrypted with a password nobody can recover. Setting a new password deletes it for good, and
			you start over with an empty vault.
		</p>
		<div class="field">
			<label for="new-password">New password</label>
			<input id="new-password" type="password" autocomplete="new-password" minlength={MIN_LENGTH} required aria-describedby="new-hint" onfocus={warmEngine} bind:value={password} />
			<p class="muted small" id="new-hint">{PASSWORD_HINT}</p>
		</div>
		<div class="field">
			<label for="new-confirm">Repeat the new password</label>
			<input id="new-confirm" type="password" autocomplete="new-password" required bind:value={confirm} />
		</div>
		<div class="actions">
			<button class="btn danger" type="submit" disabled={busy || !password || !confirm}>
				{busy ? 'Setting up…' : 'Set password and start over'}
			</button>
		</div>
		{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	</form>
{/if}

<style>
	form {
		display: grid;
		gap: var(--space-4);
		max-width: 36rem;
	}
</style>
