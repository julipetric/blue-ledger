<script>
	// The card that asks the person to record an entry. It shows the entry exactly as it will be
	// written to the book, in the monospace face, and nothing is recorded until "Record" is
	// pressed. `onDecide(true)` records, `onDecide(false)` discards. Keyboard focus moves to the
	// card when it appears, so the person can answer without hunting for it.
	import { onMount } from 'svelte';

	let { entry, summary, onDecide } = $props();

	/** @type {HTMLElement | undefined} */
	let card = $state();

	onMount(() => {
		card?.focus();
		card?.scrollIntoView({ block: 'end' });
	});
</script>

<section class="confirm" bind:this={card} tabindex="-1" aria-labelledby="confirm-h">
	<h2 id="confirm-h">Record this entry?</h2>
	<p class="summary">{summary}</p>
	<pre class="entry">{entry}</pre>
	<div class="actions">
		<button class="btn primary" type="button" onclick={() => onDecide(true)}>Record</button>
		<button class="btn" type="button" onclick={() => onDecide(false)}>Discard</button>
	</div>
</section>

<style>
	.confirm {
		display: grid;
		gap: var(--space-3);
		padding: var(--space-4) var(--space-5);
		border: var(--rule-width) solid var(--rule-strong);
		border-left: 4px solid var(--accent);
		border-radius: var(--radius);
		background: var(--sheet);
		/* The composer is pinned to the foot of the window; keep the buttons clear of it. */
		scroll-margin-bottom: 12rem;
	}

	.confirm:focus {
		outline: none;
	}

	.confirm:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}

	h2 {
		font-size: var(--step-0);
	}

	.summary {
		color: var(--ink-soft);
	}

	.entry {
		margin: 0;
		padding: var(--space-3) var(--space-4);
		overflow-x: auto;
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius);
		background: var(--paper);
		color: var(--ink);
		font-family: var(--font-figure);
		font-size: var(--step--1);
		line-height: 1.6;
		white-space: pre;
	}
</style>
