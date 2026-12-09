<script>
	// The card that asks the person to record an entry. It reads the entry back in plain
	// language (`summary.title` and `summary.lines`, the engine's description of the entry);
	// the beancount text is behind "Technical detail", in the monospace face, exactly as it
	// will be written to the book. Nothing is recorded until "Record" is pressed.
	// `onDecide(true)` records, `onDecide(false)` discards. Keyboard focus moves to the card
	// when it appears, so the person can answer without hunting for it.
	import { onMount } from 'svelte';

	/** @type {{entry: string, summary: {title: string, lines: string[]}, busy?: boolean, onDecide: (record: boolean) => void}} */
	let { entry, summary, busy = false, onDecide } = $props();

	/** @type {HTMLElement | undefined} */
	let card = $state();
	let detail = $state(false);

	onMount(() => {
		card?.focus();
		card?.scrollIntoView({ block: 'end' });
	});
</script>

<section class="confirm" bind:this={card} tabindex="-1" aria-labelledby="confirm-h">
	<h2 id="confirm-h">Record this entry?</h2>
	<p class="title">{summary.title}</p>
	{#if summary.lines.length > 0}
		<ul class="lines">
			{#each summary.lines as line}<li>{line}</li>{/each}
		</ul>
	{/if}
	<div class="technical">
		<button class="toggle" type="button" aria-expanded={detail} aria-controls="confirm-entry" onclick={() => (detail = !detail)}>
			Technical detail
		</button>
		{#if detail}
			<pre class="entry" id="confirm-entry">{entry}</pre>
		{/if}
	</div>
	<div class="actions">
		<button class="btn primary" type="button" disabled={busy} onclick={() => onDecide(true)}>Record</button>
		<button class="btn" type="button" disabled={busy} onclick={() => onDecide(false)}>Discard</button>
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

	.title {
		font-weight: 600;
	}

	.lines {
		display: grid;
		gap: var(--space-1);
		margin: 0;
		padding-left: var(--space-5);
		color: var(--ink-soft);
	}

	.technical {
		display: grid;
		gap: var(--space-2);
	}

	.toggle {
		justify-self: start;
		padding: 0;
		border: 0;
		background: none;
		color: var(--ink-soft);
		font: inherit;
		font-size: var(--step--1);
		text-decoration: underline;
		cursor: pointer;
	}

	.toggle:hover {
		color: var(--ink);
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
