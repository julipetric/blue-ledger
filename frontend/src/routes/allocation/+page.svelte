<script>
	// Allocation: the share of each plan bucket on one scale, with the plan's rule for the
	// bucket drawn on it (a cap as a line, a target range as a band), then the split by broker.
	// Shares and rule states come from the API; this view only draws them. Amount bands measure
	// money, not shares, so they are stated in words beside the bar.
	import { onMount } from 'svelte';
	import { getAll } from '$lib/api.js';
	import { money, amount, pct, points, longDate, bucketLabel, ruleState, lensOf } from '$lib/format.js';
	import { t, tm } from '$lib/i18n.svelte.js';
	import { seriesColors } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { paletteFor } from '$lib/palette.js';
	import Status from '$lib/components/Status.svelte';
	import AllocationArt from '$lib/components/art/AllocationArt.svelte';

	let d = $state(null);
	let error = $state(null);

	onMount(async () => {
		try {
			d = await getAll(['allocation', 'holdings', 'drift', 'display']);
		} catch (e) {
			error = e.message;
		}
	});

	let meta = $derived(d?.allocation._meta);
	let lens = $derived(d ? lensOf(d.display, meta.lens) : null);

	// A bucket with no configured colour takes the series palette by its place in the declared
	// bucket order (display.buckets, the order of the book's bucket definitions), the order the
	// settings colour picker previews; a bucket the book does not declare follows the declared
	// ones. The colour does not change when the list is sorted by share.
	let palette = $derived((theme.current, seriesColors()));

	let declared = $derived(Object.keys(d?.display.buckets ?? {}));
	let known = $derived(Object.keys(d?.allocation ?? {}).filter((k) => k !== '_meta'));

	let buckets = $derived(
		Object.entries(d?.allocation ?? {})
			.filter(([k]) => k !== '_meta')
			.map(([id, b]) => ({
				id,
				...b,
				label: bucketLabel(d.display, id, b.label),
				color: d.display.buckets?.[id]?.color ?? paletteFor(palette, declared, id, known),
				rules: d.drift.filter((r) => r.bucket === id)
			}))
			.sort((a, b) => b.pct - a.pct)
	);

	// Scale end: the largest share or rule bound, plus room, rounded up to 10 points.
	let scaleMax = $derived.by(() => {
		const marks = buckets.flatMap((b) => [
			b.pct,
			...b.rules.map((r) => r.target_high ?? r.threshold_pct ?? 0)
		]);
		return Math.min(100, Math.ceil((Math.max(10, ...marks) * 1.1) / 10) * 10);
	});
	let ticks = $derived(Array.from({ length: scaleMax / 10 + 1 }, (_, i) => i * 10));

	const at = (v) => `${(v / scaleMax) * 100}%`;

	let brokers = $derived(
		Object.entries(d?.holdings.by_broker ?? {})
			.filter(([, b]) => b.value > 0)
			.sort(([, a], [, b]) => b.value - a.value)
	);
	let brokerTotal = $derived(brokers.reduce((s, [, b]) => s + b.value, 0));

	function ruleText(r) {
		if (r.kind === 'max_pct') return t('allocation.rule.cap', { limit: pct(r.threshold_pct, 0) });
		if (r.kind === 'pct_range') return t('allocation.rule.target', { low: r.target_low, high: r.target_high });
		if (r.suspended) return t('allocation.rule.suspended');
		return t('allocation.rule.keep', { floor: money(r.floor, lens), cap: money(r.cap, lens) });
	}

	function driftText(r) {
		if (r.kind === 'amount_band' || r.state === 'ok' || r.suspended) return '';
		return points(r.drift_pct);
	}
</script>

<svelte:head>
	<title>{t('allocation.title')}</title>
</svelte:head>

{#if error}
	<div class="panel"><Status state="error" message={error} /></div>
{:else if !d}
	<div class="panel"><Status state="loading" lines={7} /></div>
{:else}
	<div class="page-head">
		<h1>{t('allocation.head.title')}</h1>
		<p>
			{t('allocation.head.lead', {
				net: money(meta.net_total, lens),
				lens: lens.label,
				date: longDate(meta.valuation_date)
			})}
			{#if meta.leverage > 0}
				{t('allocation.head.leverage', {
					gross: money(meta.gross_total, lens),
					borrowed: money(meta.leverage, lens)
				})}
			{/if}
		</p>
	</div>

	<section class="panel" aria-labelledby="bucket-h">
		<div class="panel-head">
			<div>
				<h2 id="bucket-h">{t('allocation.bucket.title')}</h2>
				<p>{t('allocation.bucket.lead')}</p>
			</div>
		</div>

		{#if buckets.length === 0}
			<Status state="empty" art={AllocationArt} message={t('allocation.bucket.empty')} />
		{:else}
			<div class="scale" role="table" aria-label={t('allocation.bucket.label')}>
				<div class="axis" aria-hidden="true">
					{#each ticks as tick}
						<span
							class:minor={tick % 20 !== 0}
							class:first={tick === 0}
							class:last={tick === scaleMax}
							style="left: {at(tick)}">{tick}%</span
						>
					{/each}
				</div>
				{#each buckets as b (b.id)}
					<div class="bucket" role="row">
						<div class="who" role="rowheader">
							<span class="label">
								<span class="swatch" style="background: {b.color}"></span>
								<span class="name">{b.label}</span>
							</span>
							{#each b.rules as r (r.rule)}
								{@const s = ruleState(r)}
								<span class="tag {s.key}">{driftText(r) ? t('allocation.rule.state', { state: tm(s.word), drift: driftText(r) }) : tm(s.word)}</span>
							{/each}
						</div>
						<div class="figures" role="cell">
							<strong>{pct(b.pct)}</strong>
							<span class="muted">{money(b.value, lens)}</span>
						</div>
						<div class="bar-cell" role="cell">
							<div class="lane">
								{#each ticks as tick}
									<span class="grid" style="left: {at(tick)}"></span>
								{/each}
								<span class="track-bg"></span>
								<span class="bar" style="width: {at(b.pct)}; background: {b.color}"></span>
								{#each b.rules as r (r.rule)}
									{#if r.kind === 'pct_range'}
										<span
											class="band"
											style="left: {at(r.target_low)}; width: {at(r.target_high - r.target_low)}"
										></span>
									{:else if r.kind === 'max_pct'}
										{#if b.pct > r.threshold_pct}
											<span
												class="excess"
												style="left: {at(r.threshold_pct)}; width: {at(b.pct - r.threshold_pct)}"
											></span>
										{/if}
										<span class="cap" style="left: {at(r.threshold_pct)}"></span>
									{/if}
								{/each}
							</div>
						</div>
						<div class="rule" role="cell">
							{#each b.rules as r (r.rule)}
								<span>{ruleText(r)}</span>
							{:else}
								<span class="muted">{t('allocation.rule.none')}</span>
							{/each}
						</div>
					</div>
				{/each}
			</div>
		{/if}
	</section>

	<section class="panel" aria-labelledby="broker-h">
		<div class="panel-head">
			<div>
				<h2 id="broker-h">{t('allocation.broker.title')}</h2>
				<p>{t('allocation.broker.lead')}</p>
			</div>
		</div>
		{#if brokers.length === 0}
			<Status state="empty" message={t('allocation.broker.empty')} />
		{:else}
			<div class="table-scroll">
				<table class="ledger">
					<thead>
						<tr><th>{t('allocation.broker.broker')}</th><th class="num">{lens.symbol}</th><th class="num">{t('allocation.broker.share')}</th><th class="bar-col"><span class="sr-only">{t('allocation.broker.bar')}</span></th></tr>
					</thead>
					<tbody>
						{#each brokers as [name, b] (name)}
							{@const share = (b.value / brokerTotal) * 100}
							<tr>
								<td>{name}</td>
								<td class="num">{amount(b.value)}</td>
								<td class="num">{pct(share)}</td>
								<td class="bar-col"><div class="track"><div class="fill" style="width: {share}%"></div></div></td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		{/if}
	</section>
{/if}

<style>
	.scale {
		--label-w: 0px;
		display: grid;
	}

	.axis {
		position: relative;
		height: 1.25rem;
		margin-left: var(--label-w);
		font-size: var(--step--1);
		color: var(--ink-soft);
	}

	.axis span {
		position: absolute;
		transform: translateX(-50%);
	}

	/* Alternate tick labels drop out on narrow screens, where the lane is too short for all, and
	   the labels at the two ends of the track hang inward so they stay inside the panel. */
	@media (max-width: 40rem) {
		.axis .minor {
			display: none;
		}

		.axis .first {
			transform: none;
		}

		.axis .last {
			transform: translateX(-100%);
		}
	}

	.bucket {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		grid-template-areas:
			'who figures'
			'bar bar'
			'rule rule';
		gap: var(--space-2) var(--space-4);
		padding: var(--space-4) 0;
		border-bottom: var(--rule-width) solid var(--rule);
	}


	.bucket:last-child {
		border-bottom: 0;
		padding-bottom: 0;
	}

	@media (min-width: 56rem) {
		.scale {
			/* The two label columns plus their gaps, so the axis lines up with the lanes. */
			--label-w: 26rem;
		}

		.bucket {
			grid-template-columns: 15rem 9rem 1fr;
			grid-template-areas:
				'who figures bar'
				'. . rule';
			align-items: center;
		}
	}

	.who {
		grid-area: who;
		display: grid;
		justify-items: start;
		gap: var(--space-1);
	}

	.label {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		font-weight: 600;
	}

	.swatch {
		width: 0.75rem;
		height: 0.75rem;
		border-radius: 50%;
		flex: none;
	}

	.figures {
		grid-area: figures;
		display: flex;
		gap: var(--space-3);
		align-items: baseline;
		justify-content: end;
	}

	.bar-cell {
		grid-area: bar;
	}

	/* The lane is taller than the track so a band or a cap marker can stand proud of it. */
	.lane {
		position: relative;
		height: 2rem;
	}

	.grid {
		position: absolute;
		top: 0;
		bottom: 0;
		border-left: var(--rule-width) dashed var(--rule);
	}

	.track-bg,
	.bar {
		position: absolute;
		top: 0.5rem;
		bottom: 0.5rem;
		border-radius: 999px;
	}

	.track-bg {
		inset-inline: 0;
		background: var(--band);
		box-shadow: inset 0 0 0 1px var(--rule);
	}

	.bar {
		left: 0;
		min-width: 0.5rem;
	}

	/* The target range, over the bar and translucent so the bar shows through. */
	.band {
		position: absolute;
		top: 0.125rem;
		bottom: 0.125rem;
		background: color-mix(in srgb, var(--accent) 18%, transparent);
		border: 2px solid var(--accent);
		border-radius: 6px;
	}

	/* The part of the share above a cap, hatched in red ink so it reads without colour. */
	.excess {
		position: absolute;
		top: 0.5rem;
		bottom: 0.5rem;
		border-radius: 0 999px 999px 0;
		background: repeating-linear-gradient(-45deg, var(--red) 0 2px, var(--red-wash) 2px 5px);
	}

	.cap {
		position: absolute;
		top: 0;
		bottom: 0;
		width: 4px;
		margin-left: -2px;
		border-radius: 2px;
		background: var(--red);
		box-shadow: 0 0 0 2px var(--sheet);
	}

	.rule {
		grid-area: rule;
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--space-1) var(--space-3);
		font-size: var(--step--1);
		color: var(--ink-soft);
	}

	.bar-col {
		width: 40%;
		min-width: 6rem;
	}

	.bar-col .track {
		height: 0.625rem;
	}

	/* On a phone the name and its state tags take a line, the share and amount the next, then
	   the bar spans the full width. */
	@media (max-width: 30rem) {
		.bucket {
			grid-template-columns: minmax(0, 1fr);
			grid-template-areas:
				'who'
				'figures'
				'bar'
				'rule';
		}

		.who {
			display: flex;
			flex-wrap: wrap;
			align-items: center;
			gap: var(--space-1) var(--space-2);
		}

		.figures {
			flex-wrap: wrap;
			justify-content: start;
		}
	}
</style>
