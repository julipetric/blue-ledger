<script>
	// Shown when a valid session exists but the vault key is not in memory (a page reload, or
	// Lock): the password is asked again and derives the key that opens the portfolio.
	import { auth } from '$lib/auth.svelte.js';
	import { vault, unlock, signOutAll, messagesOf } from '$lib/vault.svelte.js';

	let password = $state('');
	let busy = $state(false);
	let error = $state(null);

	async function submit() {
		busy = true;
		error = null;
		try {
			await unlock(password);
			password = '';
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			busy = false;
		}
	}

	async function leave() {
		busy = true;
		error = null;
		try {
			await signOutAll();
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			busy = false;
		}
	}
</script>

<section class="card" aria-labelledby="unlock-h">
	<h1 id="unlock-h">Unlock your portfolio</h1>
	<p class="muted">
		Your portfolio is encrypted. Enter your password to open it in this browser; the password never leaves it.
	</p>
	<form
		onsubmit={(e) => {
			e.preventDefault();
			submit();
		}}
	>
		<div class="field">
			<label for="unlock-email">Email</label>
			<input id="unlock-email" type="email" value={auth.session?.user?.email ?? ''} readonly autocomplete="username" />
		</div>
		<div class="field">
			<label for="unlock-password">Password</label>
			<input id="unlock-password" type="password" autocomplete="current-password" required bind:value={password} />
		</div>
		<div class="actions">
			<button class="btn primary" type="submit" disabled={busy || !password}>
				{busy ? (vault.stage ? `${vault.stage}…` : 'Unlocking…') : 'Unlock'}
			</button>
			<button class="btn" type="button" disabled={busy} onclick={leave}>Sign out</button>
		</div>
		{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	</form>
</section>

<style>
	section {
		display: grid;
		gap: var(--space-4);
		max-width: 28rem;
		margin: var(--space-6) auto;
	}

	form {
		display: grid;
		gap: var(--space-4);
	}
</style>
