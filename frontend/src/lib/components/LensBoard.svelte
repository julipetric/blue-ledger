<script module>
	// The figures roll into place once per page load, the first time a board is shown; later
	// boards (a new revision, another visit to the dashboard) appear settled.
	let played = false;

	// How far from its final value a figure starts, and how long the roll takes.
	const START = 0.86;
	const ROLL_MS = 420;
</script>

<script>
	// The portfolio's value in each configured lens, one card per lens. display.lenses lists the
	// planning lens first; its card is the lead: solid blue, wider, carrying the gain since the
	// first contribution. The other lenses are white cards with a chip tinted by position; from
	// the fourth lens on the chip is neutral and a leading dot takes the matching series colour.
	import { onMount } from 'svelte';
	import { money, signedPct } from '$lib/format.js';
	import { lensTone } from '$lib/lensTone.js';
	import { seriesColors } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { paletteAt } from '$lib/palette.js';
	import { t } from '$lib/i18n.svelte.js';

	let { totals, lenses, gainPct = null } = $props();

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

	// The series palette of the active theme; the dot of a lens past the third wraps over it.
	let palette = $derived((theme.current, seriesColors()));
	const dotColor = (tone) => (tone.dot == null ? null : paletteAt(palette, tone.dot));

	let rows = $derived(
		lenses
			.filter((l) => totals[l.id] != null)
			.map((l, i) => ({ lens: l.id, def: l, name: l.label, note: l.note, total: totals[l.id], tone: lensTone(i) }))
	);
</script>

<dl class="board">
	{#each rows as row, i (row.lens)}
		<div class="card" class:hero={i === 0}>
			<dt class="chip" style:background={i === 0 ? null : row.tone.bg} style:color={i === 0 ? null : row.tone.fg}>
				{#if dotColor(row.tone)}
					<span class="dot" style:background={dotColor(row.tone)} aria-hidden="true"></span>
				{/if}
				{row.name}
			</dt>
			<dd class="figure">{money(shown(row.total), row.def, 2)}</dd>
			{#if i === 0 && gainPct != null}
				<dd class="pill" class:loss={gainPct < 0}>
					<strong>{signedPct(gainPct)}</strong>
					{t('home.board.sinceFirst')}
				</dd>
			{/if}
			<dd class="note">{row.note}</dd>
		</div>
	{/each}
</dl>

<style>
	.board {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-4);
		margin: 0;
	}

	.card {
		position: relative;
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		flex: 1 1 12rem;
		max-width: 24rem;
		min-width: 0;
		padding: var(--space-5);
		overflow: hidden;
		background: var(--sheet);
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-panel);
		box-shadow: var(--shadow-panel);
		container-type: inline-size;
	}

	.card.hero {
		flex: 1.45 1 22rem;
		max-width: none;
		background: var(--hero);
		border-color: var(--hero);
		color: var(--on-hero);
	}

	/* A lead lens on its own does not stretch across the whole row. */
	.card.hero:only-child {
		flex-grow: 0;
		flex-basis: 36rem;
	}

	/* The sun disc crops the top-right corner. The chip is kept clear of it, and the gap under
	   the chip (--chip-gap) puts the figure below its lower edge: white text on the sun colour
	   does not reach 3:1. */
	.card.hero {
		--disc-size: 8rem;
		--disc-offset: 2.5rem;
		--disc-reach: calc(var(--disc-size) - var(--disc-offset));
		--chip-gap: 3rem;
	}

	.card.hero::after {
		content: '';
		position: absolute;
		inset-block-start: calc(-1 * var(--disc-offset));
		inset-inline-end: calc(-1 * var(--disc-offset));
		width: var(--disc-size);
		height: var(--disc-size);
		border-radius: 50%;
		background: var(--sun);
	}

	.card.hero > * {
		position: relative;
		z-index: 1;
	}

	.chip {
		display: inline-block;
		max-width: calc(100% - var(--disc-reach, 0px));
		padding: 0.25rem 0.75rem;
		border-radius: 999px;
		font-size: var(--step--1);
		font-weight: 650;
		line-height: 1.3;
		text-wrap: balance;
	}

	/* The series-colour dot of a neutral chip. */
	.dot {
		display: inline-block;
		width: 0.5rem;
		height: 0.5rem;
		margin-inline-end: 0.4rem;
		border-radius: 50%;
		vertical-align: 0.05em;
	}

	/* White at 12% over the hero keeps the chip text above 4.5:1. */
	.hero .chip {
		background: color-mix(in srgb, var(--on-hero) 12%, var(--hero));
		color: var(--on-hero);
		margin-block-end: var(--chip-gap);
	}

	/* A figure scales with its card's width so a long amount stays on one line: a 16-character
	   amount such as "$ 123.456.789,00" is about 7.4em wide in Funnel Display, which these
	   coefficients keep inside the card's content box. */
	.figure {
		margin: var(--space-4) 0 0;
		font-family: var(--font-display);
		font-weight: 700;
		font-size: clamp(1rem, 13cqi, 2rem);
		letter-spacing: -0.03em;
		line-height: 1.1;
		white-space: nowrap;
	}

	.hero .figure {
		margin-block-start: 0;
		font-size: clamp(1.75rem, 12cqi, 3.5rem);
	}

	.pill {
		display: inline-block;
		margin: var(--space-4) 0 0;
		padding: 0.25rem 0.75rem;
		border-radius: 999px;
		background: var(--green-wash);
		color: var(--green);
		font-size: var(--step--1);
		line-height: 1.3;
	}

	.pill strong {
		font-weight: 700;
	}

	.pill.loss {
		background: var(--red-wash);
		color: var(--red);
	}

	.note {
		margin: var(--space-2) 0 0;
		color: var(--ink-soft);
		font-size: var(--step--1);
	}

	.hero .note {
		color: color-mix(in srgb, var(--on-hero) 90%, transparent);
	}

	/* Below 48rem every card takes its own row. */
	@media (max-width: 47.999rem) {
		.card,
		.card.hero,
		.card.hero:only-child {
			flex: 1 1 100%;
			max-width: none;
		}

		.card.hero {
			--disc-size: 6rem;
			--disc-offset: 2rem;
			--chip-gap: 1.5rem;
		}
	}
</style>
