<script>
	// The page a password-recovery link opens. Only the recovery session it creates proves the
	// email, so the form is offered to that session alone.
	import { goto } from '$app/navigation';
	import {
		auth,
		initAuth,
		updatePassword,
		passwordProblem,
		MIN_PASSWORD_LENGTH,
		PASSWORD_HINT
	} from '$lib/auth.svelte.js';
	import { messagesOf } from '$lib/account.svelte.js';
	import Status from '$lib/components/Status.svelte';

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
		const problem = passwordProblem(password);
		if (problem) return void (error = problem);
		if (mismatch) return void (error = 'The passwords do not match.');
		busy = true;
		try {
			await updatePassword(password, { tolerateSame: true });
			password = confirm = '';
			auth.recovery = false;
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

{#if !auth.ready}
	<Status state="loading" lines={3} />
{:else if !auth.session || !auth.recovery}
	<p class="notice section" role="alert">
		Open the link from the reset email to set a new password. If it is invalid or has expired,
		<a href="/login/forgot">request a new one.</a>
	</p>
{:else}
	<form class="card section" onsubmit={(e) => { e.preventDefault(); submit(); }} aria-labelledby="new-h">
		<h2 id="new-h">{auth.session.user.email}</h2>
		<div class="field">
			<label for="new-password">New password</label>
			<input id="new-password" type="password" autocomplete="new-password" minlength={MIN_PASSWORD_LENGTH} required aria-describedby="new-hint" bind:value={password} />
			<p class="muted small" id="new-hint">{PASSWORD_HINT}</p>
		</div>
		<div class="field">
			<label for="new-confirm">Repeat the new password</label>
			<input id="new-confirm" type="password" autocomplete="new-password" required bind:value={confirm} />
		</div>
		<div class="actions">
			<button class="btn primary" type="submit" disabled={busy || !password || !confirm}>
				{busy ? 'Saving…' : 'Set password'}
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
