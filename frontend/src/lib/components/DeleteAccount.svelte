<script>
	// Deleting the account: everything stored for it goes at once, after the person types the
	// confirmation word. The session ends with the account, so the person lands on the home page.
	import { goto } from '$app/navigation';
	import { DELETE_CONFIRMATION, deleteAccount, messagesOf } from '$lib/account.svelte.js';

	let confirmation = $state('');
	let busy = $state(false);
	let error = $state(null);

	async function erase() {
		busy = true;
		error = null;
		try {
			await deleteAccount();
			goto('/');
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			busy = false;
		}
	}
</script>

<div class="card stack" aria-labelledby="del-h">
	<h3 id="del-h">Delete account</h3>
	<p>
		Deletes the account with its portfolio, settings, conversations and activity record, right away. This cannot be
		undone.
	</p>
	<form
		class="stack"
		onsubmit={(e) => {
			e.preventDefault();
			erase();
		}}
	>
		<div class="field narrow">
			<label for="delete-confirm">Type {DELETE_CONFIRMATION} to confirm</label>
			<input id="delete-confirm" type="text" autocomplete="off" spellcheck="false" bind:value={confirmation} />
		</div>
		<div class="actions">
			<button class="btn danger" type="submit" disabled={busy || confirmation !== DELETE_CONFIRMATION}>
				{busy ? 'Deleting…' : 'Delete account'}
			</button>
		</div>
	</form>
	{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
</div>

<style>
	.stack {
		display: grid;
		gap: var(--space-3);
		justify-items: start;
	}

	h3 {
		font-size: var(--step-0);
	}

	.narrow {
		max-width: 16rem;
	}
</style>
