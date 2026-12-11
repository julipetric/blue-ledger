<script>
	// Loading, error and empty states, drawn to sit inside a panel. A load shows rounded
	// placeholder lines where the content will appear; an error says what failed, where the data
	// is expected to come from and offers to try again; an empty state is a dashed frame around
	// the sentence that says what is missing and what to do, under an optional spot illustration
	// (`art`, a component that takes no props).
	import { DATA_MODE } from '$lib/api.js';
	import { t } from '$lib/i18n.svelte.js';

	let { state, message = '', lines = 4, art = null } = $props();
</script>

{#if state === 'loading'}
	<div class="loading" aria-busy="true" aria-label={t('status.loading')}>
		{#each { length: lines } as _, i}
			<span style="width: {92 - ((i * 23) % 40)}%"></span>
		{/each}
	</div>
{:else if state === 'error'}
	<div class="error" role="alert">
		<p><strong>{t('status.error')}</strong> {message}</p>
		<p class="muted small">
			{#if DATA_MODE === 'live'}
				{@const [before, after] = t('status.live', { command: '{command}' }).split('{command}')}
				{before}<code>uv run uvicorn backend.main:app --port 5001</code>{after}
			{:else}
				{@const [before, after] = t('status.static', { command: '{command}' }).split('{command}')}
				{before}<code>uv run python scripts/export_static.py</code>{after}
			{/if}
		</p>
		<button class="btn small retry" type="button" onclick={() => location.reload()}>{t('status.retry')}</button>
	</div>
{:else if state === 'empty'}
	<div class="empty">
		{#if art}
			{@const Art = art}
			<Art />
		{/if}
		<p>{message}</p>
	</div>
{/if}

<style>
	.loading {
		display: grid;
		gap: var(--space-4);
		padding: var(--space-2) 0;
	}

	.loading span {
		display: block;
		height: 0.75rem;
		border-radius: 999px;
		background: var(--band);
		animation: pulse 1.4s ease-in-out infinite alternate;
	}

	@keyframes pulse {
		from {
			opacity: 0.45;
		}
		to {
			opacity: 1;
		}
	}

	.error {
		display: grid;
		justify-items: start;
		gap: var(--space-2);
		padding: var(--space-4);
		border-left: 3px solid var(--red);
		border-radius: 0 var(--radius-control) var(--radius-control) 0;
		background: var(--red-wash);
	}

	.retry {
		margin-top: var(--space-2);
	}

	.empty {
		display: grid;
		justify-items: center;
		gap: var(--space-3);
		padding: var(--space-5) var(--space-4);
		border: var(--rule-width) dashed var(--rule);
		border-radius: var(--radius-control);
		color: var(--ink-soft);
		text-align: center;
		text-wrap: balance;
	}

	/* The message is the empty state's heading: the display face at the panel-title step. */
	.empty p {
		max-width: none;
		margin: 0;
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 650;
		letter-spacing: -0.02em;
		line-height: 1.25;
	}

	.empty :global(svg) {
		width: 9.375rem;
		max-width: 100%;
		height: auto;
	}

	code {
		font-size: 0.9em;
		overflow-wrap: anywhere;
	}
</style>
