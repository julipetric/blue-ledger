<script>
	// Deleting the account: everything stored for it goes at once, after the person types the
	// confirmation word. The session ends with the account, so the person lands on the home page.
	import { goto } from '$app/navigation';
	import { DELETE_CONFIRMATION, deleteAccount, messagesOf } from '$lib/account.svelte.js';
	import { t, tm } from '$lib/i18n.svelte.js';

	let confirmation = $state('');
	let busy = $state(false);
	/** Raw messages of the failed deletion: catalog keys or server text. */
	let error = $state(null);

	async function erase() {
		busy = true;
		error = null;
		try {
			await deleteAccount();
			goto('/');
		} catch (e) {
			error = messagesOf(e);
		} finally {
			busy = false;
		}
	}
</script>

<div class="card stack" aria-labelledby="del-h">
	<h3 id="del-h">{t('account.delete.title')}</h3>
	<p>{t('account.delete.text')}</p>
	<form
		class="stack"
		onsubmit={(e) => {
			e.preventDefault();
			erase();
		}}
	>
		<div class="field narrow">
			<label for="delete-confirm">{t('account.delete.confirmLabel', { word: DELETE_CONFIRMATION })}</label>
			<input id="delete-confirm" type="text" autocomplete="off" spellcheck="false" bind:value={confirmation} />
		</div>
		<div class="actions">
			<button class="btn danger" type="submit" disabled={busy || confirmation !== DELETE_CONFIRMATION}>
				{busy ? t('account.delete.deleting') : t('account.delete.title')}
			</button>
		</div>
	</form>
	{#if error}<p class="notice alert" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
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
