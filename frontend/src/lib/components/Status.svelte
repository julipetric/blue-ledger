<script>
	// Loading, error and empty states. A load shows ruled placeholder lines where the content
	// will appear; an error says what failed and where the data is expected to come from.
	import { DATA_MODE } from '$lib/api.js';
	import { t } from '$lib/i18n.svelte.js';

	let { state, message = '', lines = 4 } = $props();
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
	</div>
{:else if state === 'empty'}
	<p class="empty muted">{message}</p>
{/if}

<style>
	.loading {
		display: grid;
		gap: var(--space-4);
		padding: var(--space-4) 0;
	}

	.loading span {
		display: block;
		height: 0.75rem;
		border-radius: var(--radius);
		background: var(--rule);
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
		gap: var(--space-2);
		padding: var(--space-4);
		border-left: 3px solid var(--red);
		background: var(--red-wash);
	}

	.empty {
		padding: var(--space-4) 0;
		border-top: var(--rule-width) solid var(--rule);
		border-bottom: var(--rule-width) solid var(--rule);
	}

	code {
		font-size: 0.9em;
	}
</style>
