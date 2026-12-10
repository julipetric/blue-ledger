<script>
	// The card that asks the person to record an entry, in the journal and in the assistant's
	// conversation. It reads the entry back in plain language (`summary.title` and
	// `summary.lines`, the engine's description of the entry); the beancount text is behind
	// "Technical detail", in the monospace face, exactly as it will be written to the book.
	// Nothing is recorded until "Record" is pressed. `onDecide(true)` records, `onDecide(false)`
	// discards; `busy` disables both buttons while an answer is under way.
	// A card whose `outcome` is set has been answered: the outcome replaces the buttons and the
	// card no longer takes keyboard focus. An open card takes it when it appears, so the person
	// can answer without hunting for it.
	import { onMount } from 'svelte';
	import { t } from '$lib/i18n.svelte.js';

	/** @type {{entry: string, summary: {title: string, lines: string[]}, busy?: boolean, outcome?: string | null, onDecide: (record: boolean) => void}} */
	let { entry, summary, busy = false, outcome = null, onDecide } = $props();

	// Several cards can be on one page, so the ids that tie the labels to their parts are per card.
	const uid = $props.id();

	/** @type {HTMLElement | undefined} */
	let card = $state();
	let detail = $state(false);

	onMount(() => {
		if (outcome !== null) return;
		card?.focus();
		card?.scrollIntoView({ block: 'end' });
	});
</script>

<section class="confirm" class:settled={outcome !== null} bind:this={card} tabindex="-1" aria-labelledby="{uid}-h">
	<h2 id="{uid}-h">{outcome === null ? t('assistant.card.question') : t('assistant.card.proposed')}</h2>
	<p class="title">{summary.title}</p>
	{#if summary.lines.length > 0}
		<ul class="lines">
			{#each summary.lines as line}<li>{line}</li>{/each}
		</ul>
	{/if}
	<div class="technical">
		<button class="toggle" type="button" aria-expanded={detail} aria-controls="{uid}-entry" onclick={() => (detail = !detail)}>
			{t('assistant.card.technical')}
		</button>
		{#if detail}
			<pre class="entry" id="{uid}-entry">{entry}</pre>
		{/if}
	</div>
	{#if outcome === null}
		<div class="actions">
			<button class="btn primary" type="button" disabled={busy} onclick={() => onDecide(true)}>{t('assistant.card.record')}</button>
			<button class="btn" type="button" disabled={busy} onclick={() => onDecide(false)}>{t('assistant.card.discard')}</button>
		</div>
	{:else}
		<p class="outcome" role="status">{outcome}</p>
	{/if}
</section>

<style>
	/* The card is a decision: the question, what the entry does in plain words, then the two
	   answers. While it is open it carries an accent border and halo; an answered card is flat
	   and neutral. */
	.confirm {
		display: grid;
		gap: var(--space-3);
		padding: var(--space-5);
		border: var(--rule-width) solid var(--accent);
		border-radius: var(--radius-panel);
		background: var(--sheet);
		box-shadow: 0 0 0 3px var(--accent-wash);
		/* The composer is pinned to the foot of the window; keep the buttons clear of it. */
		scroll-margin-bottom: 12rem;
	}

	.confirm.settled {
		border-color: var(--rule);
		background: var(--band);
		box-shadow: none;
	}

	.confirm:focus {
		outline: none;
	}

	.confirm:focus-visible {
		outline: 2px solid var(--accent);
		outline-offset: 4px;
	}

	h2 {
		font-family: var(--font-ui);
		font-size: var(--step--1);
		font-weight: 650;
		letter-spacing: 0;
		color: var(--accent);
	}

	.settled h2 {
		color: var(--ink-soft);
	}

	.title {
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 650;
		letter-spacing: -0.02em;
		line-height: 1.3;
	}

	.lines {
		display: grid;
		margin: 0;
		padding: 0;
		list-style: none;
		border-top: var(--rule-width) solid var(--rule);
	}

	.lines li {
		padding: var(--space-2) 0;
		border-bottom: var(--rule-width) solid var(--rule);
		color: var(--ink);
	}

	.technical {
		display: grid;
		gap: var(--space-2);
	}

	/* A quiet disclosure: secondary ink, small, with a chevron that turns when it opens. */
	.toggle {
		display: inline-flex;
		align-items: center;
		gap: var(--space-1);
		justify-self: start;
		padding: var(--space-1) 0;
		border: 0;
		background: none;
		color: var(--ink-soft);
		font: inherit;
		font-size: var(--step--1);
		cursor: pointer;
	}

	.toggle::before {
		content: '';
		width: 0.4rem;
		height: 0.4rem;
		border-right: 2px solid currentColor;
		border-bottom: 2px solid currentColor;
		transform: rotate(-45deg);
		transition: transform 150ms ease;
	}

	.toggle[aria-expanded='true']::before {
		transform: rotate(45deg);
	}

	.toggle:hover {
		color: var(--ink);
	}

	.entry {
		margin: 0;
		padding: var(--space-3) var(--space-4);
		overflow-x: auto;
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-control);
		background: var(--band);
		color: var(--ink);
		font-family: var(--font-figure);
		font-size: var(--step--1);
		line-height: 1.6;
		white-space: pre;
	}

	.actions {
		margin-top: var(--space-1);
	}

	.actions .btn.primary {
		min-width: 8rem;
	}

	.outcome {
		font-weight: 600;
	}

	@media (max-width: 30rem) {
		.actions .btn {
			flex: 1;
		}
	}
</style>
