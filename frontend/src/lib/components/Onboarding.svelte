<script>
	// An account with no book yet: choose how to start one. The server creates the book and
	// keeps it encrypted at rest.
	import { createBook, messagesOf } from '$lib/account.svelte.js';

	let busy = $state(null);
	let error = $state(null);

	/** @param {'demo' | 'empty'} seed */
	async function start(seed) {
		busy = seed;
		error = null;
		try {
			await createBook(seed);
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			busy = null;
		}
	}
</script>

<section class="card" aria-labelledby="onboard-h">
	<h2 id="onboard-h">Set up your portfolio</h2>
	<p class="muted">
		Begin with the demo portfolio to explore every page with sample holdings you can edit, or start empty and record your
		own entries in the journal.
	</p>
	<div class="actions">
		<button class="btn primary" type="button" disabled={busy !== null} onclick={() => start('demo')}>
			{busy === 'demo' ? 'Creating…' : 'Start with the demo portfolio'}
		</button>
		<button class="btn" type="button" disabled={busy !== null} onclick={() => start('empty')}>
			{busy === 'empty' ? 'Creating…' : 'Start empty'}
		</button>
	</div>
	{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
</section>

<style>
	section {
		display: grid;
		gap: var(--space-4);
		margin-bottom: var(--space-6);
	}
</style>
