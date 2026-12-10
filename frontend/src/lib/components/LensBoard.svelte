<script module>
	// The figures roll into place once per page load, the first time a board is shown; later
	// boards (a new revision, another visit to the dashboard) appear settled.
	let played = false;

	// How far from its final value a figure starts, and how long the roll takes.
	const START = 0.86;
	const ROLL_MS = 420;
</script>

<script>
	// The portfolio's value in each configured lens, set like an exchange-house board. Rows
	// follow display.lenses, which lists the planning lens first; its row is the lead, set large
	// on the left, and the other lenses stack beside it (below it on narrow screens).
	import { onMount } from 'svelte';
	import { money } from '$lib/format.js';

	let { totals, lenses } = $props();

	// 0..1 progress of the opening roll; 1 is the settled board.
	let progress = $state(1);

	onMount(() => {
		if (played || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
		played = true;
		progress = 0;
		const began = performance.now();
		let frame = requestAnimationFrame(function tick(now) {
			const k = Math.min(1, (now - began) / ROLL_MS);
			progress = k;
			if (k < 1) frame = requestAnimationFrame(tick);
		});
		return () => cancelAnimationFrame(frame);
	});

	// Ease-out, so the digits slow as they land.
	const settle = (k) => 1 - (1 - k) ** 3;
	const shown = (value) => (progress >= 1 ? value : value * (START + (1 - START) * settle(progress)));

	let rows = $derived(
		lenses
			.filter((l) => totals[l.id] != null)
			.map((l) => ({ lens: l.id, def: l, name: l.label, note: l.note, total: totals[l.id] }))
	);
</script>

<dl class="board">
	{#each rows as row, i (row.lens)}
		<div class="row" class:lead={i === 0}>
			<dt>
				<span class="name">{row.name}</span>
				<span class="note">{row.note}</span>
			</dt>
			<dd>{money(shown(row.total), row.def, 2)}</dd>
		</div>
	{/each}
</dl>

<style>
	.board {
		position: relative;
		display: grid;
		gap: 0 var(--space-6);
		margin: 0;
		padding: var(--space-5) var(--space-5) var(--space-5) var(--space-6);
		overflow: hidden;
		background: var(--hero);
		color: var(--on-hero);
		border-radius: var(--radius-panel);
	}

	/* A sun rule down the left edge. */
	.board::before {
		content: '';
		position: absolute;
		inset: 0 auto 0 var(--space-4);
		width: 2px;
		background: var(--sun);
		opacity: 0.85;
	}

	.row {
		container-type: inline-size;
		display: grid;
		align-content: start;
		gap: var(--space-2);
		min-width: 0;
		padding: var(--space-4) 0;
	}

	.row + .row {
		border-top: var(--rule-width) solid color-mix(in srgb, var(--on-hero) 24%, transparent);
	}

	dt {
		display: grid;
		gap: 0.15rem;
	}

	.name {
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 500;
		letter-spacing: -0.01em;
		line-height: 1.2;
	}

	.note {
		color: color-mix(in srgb, var(--on-hero) 85%, transparent);
		font-size: var(--step--1);
	}

	/* Figures scale with their row's width so a long amount stays on one line. */
	dd {
		margin: 0;
		font-family: var(--font-figure);
		font-stretch: 87.5%;
		font-weight: 450;
		font-size: min(var(--step-3), 11cqi);
		letter-spacing: -0.03em;
		line-height: 1.1;
		white-space: nowrap;
	}

	.lead .name {
		font-size: var(--step-2);
	}

	.lead dd {
		font-size: min(var(--step-board), 12.5cqi);
		font-weight: 500;
	}

	@media (min-width: 48rem) {
		.board {
			grid-template-columns: minmax(0, 1.65fr) minmax(0, 1fr);
			grid-auto-flow: row;
			padding-block: var(--space-4);
		}

		.lead {
			grid-row: 1 / span 6;
			align-content: center;
			gap: var(--space-3);
			padding: var(--space-5) 0;
		}

		.lead + .row {
			border-top: 0;
		}

		.row:not(.lead) {
			grid-column: 2;
			padding-left: var(--space-5);
			border-left: var(--rule-width) solid color-mix(in srgb, var(--on-hero) 24%, transparent);
		}
	}

	@media (max-width: 36rem) {
		.board {
			padding: var(--space-3) var(--space-4) var(--space-3) var(--space-5);
		}

		.board::before {
			inset-inline-start: var(--space-3);
		}
	}
</style>
