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
		border: var(--rule-width) solid var(--rule-strong);
		border-radius: var(--radius);
		background: var(--sheet);
	}

	summary {
		display: flex;
		flex-wrap: wrap;
		justify-content: space-between;
		gap: var(--space-2);
		padding: var(--space-2) var(--space-3);
		cursor: pointer;
	}

	.label {
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
	}

	ul {
		margin: 0;
		padding: var(--space-2) var(--space-3) var(--space-3);
		list-style: none;
		max-height: 14rem;
		overflow-y: auto;
		border-top: var(--rule-width) solid var(--rule);
	}

	li label {
		display: flex;
		gap: var(--space-2);
		padding: var(--space-1) 0;
		font-size: var(--step--1);
	}

	p {
		padding: var(--space-3);
	}
</style>
