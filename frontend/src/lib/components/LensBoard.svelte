<script>
	// The portfolio's value in each of the four lenses, set like an exchange-house board.
	// The order is fixed: the planning lens (MEP dollars) first, then the other dollar, then
	// pesos nominal and pesos of the real lens's base date.
	import { usd, ars, monthYear } from '$lib/format.js';

	let { totals, realBaseDate = null } = $props();

	let rows = $derived([
		{
			lens: 'USDMEP',
			name: 'MEP dollars',
			note: 'Dollars bought with pesos through local bonds; the plan measures in these.',
			value: usd(totals.USDMEP, 'US$', 2)
		},
		{
			lens: 'USDCCL',
			name: 'CCL dollars',
			note: 'Dollars moved abroad through bonds or CEDEARs.',
			value: usd(totals.USDCCL, 'US$', 2)
		},
		{
			lens: 'ARS',
			name: 'Pesos',
			note: 'Nominal pesos at the valuation date.',
			value: ars(totals.ARS)
		},
		{
			lens: 'ARS_REAL',
			name: realBaseDate ? `Pesos of ${monthYear(realBaseDate)}` : 'Constant pesos',
			note: 'Pesos adjusted for inflation with the CER index.',
			value: ars(totals.ARS_REAL)
		}
	]);
</script>

<dl class="board">
	{#each rows as row, i (row.lens)}
		<div class="row" class:lead={i === 0}>
			<dt>
				<span class="name">{row.name}</span>
				<span class="note">{row.note}</span>
			</dt>
			<dd>{row.value}</dd>
		</div>
	{/each}
</dl>

<style>
	.board {
		margin: 0;
		padding: var(--space-2) var(--space-5);
		background: var(--board);
		color: var(--board-ink);
		border-radius: var(--radius);
	}

	.row {
		display: grid;
		grid-template-columns: 1fr auto;
		align-items: baseline;
		gap: var(--space-1) var(--space-5);
		padding: var(--space-4) 0;
	}

	.row + .row {
		border-top: var(--rule-width) solid var(--board-rule);
	}

	dt {
		display: grid;
		gap: 0.1rem;
	}

	.name {
		font-weight: 600;
	}

	.note {
		color: var(--board-soft);
		font-size: var(--step--1);
	}

	dd {
		margin: 0;
		font-family: var(--font-figure);
		font-stretch: 87.5%;
		font-weight: 450;
		font-size: var(--step-2);
		letter-spacing: -0.02em;
		text-align: right;
		white-space: nowrap;
	}

	.lead dd {
		font-size: var(--step-4);
		font-weight: 500;
	}

	@media (max-width: 36rem) {
		.board {
			padding: var(--space-1) var(--space-4);
		}

		.row {
			grid-template-columns: 1fr;
		}

		dd,
		.lead dd {
			text-align: left;
		}

		.lead dd {
			font-size: var(--step-3);
		}
	}
</style>
