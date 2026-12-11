<script>
	// Multi-select for ledger accounts: a disclosure with one checkbox per account, and the
	// selection summarised in its label. `selected` is the bound list of account names.
	import { t } from '$lib/i18n.svelte.js';

	let { label, options, selected = $bindable([]) } = $props();
</script>

<details class="picker">
	<summary>
		<span class="label">{label}</span>
		<span class="muted small">{selected.length === 0 ? t('account.picker.none') : t('account.picker.selected', { count: selected.length })}</span>
	</summary>
	{#if options.length === 0}
		<p class="muted small">{t('account.picker.empty')}</p>
	{:else}
		<ul>
			{#each options as account (account)}
				<li>
					<label>
						<input type="checkbox" value={account} bind:group={selected} />
						<span>{account}</span>
					</label>
				</li>
			{/each}
		</ul>
	{/if}
</details>

<style>
	.picker {
		border: var(--rule-width) solid var(--control-border);
		border-radius: var(--radius-control);
		background: var(--sheet);
	}

	.picker:hover {
		border-color: var(--ink-soft);
	}

	.picker[open] {
		border-color: var(--accent);
	}

	summary {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-1) var(--space-3);
		min-height: calc(var(--control-height) - 2px);
		padding: var(--space-2) var(--space-3);
		border-radius: var(--radius-control);
		cursor: pointer;
		list-style: none;
	}

	summary::-webkit-details-marker {
		display: none;
	}

	/* The disclosure caret turns when the list opens. */
	summary::after {
		content: '';
		flex: none;
		width: 0.5rem;
		height: 0.5rem;
		margin-left: auto;
		border-right: 2px solid var(--ink-soft);
		border-bottom: 2px solid var(--ink-soft);
		transform: translateY(-0.15rem) rotate(45deg);
		transition: transform 150ms ease;
	}

	.picker[open] summary::after {
		transform: translateY(0.1rem) rotate(-135deg);
	}

	.label {
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
	}

	ul {
		margin: 0;
		padding: var(--space-2) var(--space-2) var(--space-2);
		list-style: none;
		max-height: 14rem;
		overflow-y: auto;
		border-top: var(--rule-width) solid var(--rule);
	}

	li label {
		display: flex;
		align-items: center;
		gap: var(--space-3);
		min-height: 2.25rem;
		padding: var(--space-1) var(--space-2);
		border-radius: var(--radius-control);
		font-size: var(--step--1);
		cursor: pointer;
	}

	li label:hover {
		background: var(--row-hover);
	}

	li label:has(input:checked) {
		background: var(--accent-wash);
	}

	li input {
		width: 1.05rem;
		height: 1.05rem;
		flex: none;
		margin: 0;
	}

	p {
		padding: var(--space-3);
	}
</style>
