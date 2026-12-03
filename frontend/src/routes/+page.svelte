<script>
	// Dashboard: the portfolio in its four lenses, the running result since the first
	// contribution, the portfolio against a blue-dollar benchmark, and what the plan flags.
	// The benchmark is what the same contributions would be worth had each bought informal
	// (blue) dollars on its date.
	import { onMount } from 'svelte';
	import { getAll } from '$lib/api.js';
	import { token } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { usd, signedUsd, signedPct, longDate, compact, bucketLabel, ruleState } from '$lib/format.js';
	import LensBoard from '$lib/components/LensBoard.svelte';
	import ChartBox from '$lib/components/ChartBox.svelte';
	import Status from '$lib/components/Status.svelte';

	let d = $state(null);
	let error = $state(null);

	onMount(async () => {
		try {
			d = await getAll(['snapshot', 'benchmark', 'milestones', 'display']);
		} catch (e) {
			error = e.message;
		}
	});

	let summary = $derived(d?.snapshot.summary);
	let lastBench = $derived(d?.benchmark.at(-1));
	let flagged = $derived((d?.snapshot.drift ?? []).filter((r) => !r.suspended && r.state !== 'ok'));
	let nextMilestone = $derived(Object.values(d?.milestones ?? {}).find((m) => !m.done));

	let chartOptions = $derived(d && d.benchmark.length > 0 ? benchmarkOptions(d.benchmark, theme.current) : null);

	function benchmarkOptions(rows) {
		const accent = token('accent');
		const soft = token('ink-soft');
		return {
			tooltip: {
				trigger: 'axis',
				valueFormatter: (v) => usd(v)
			},
			legend: { top: 0, left: 0, itemWidth: 18 },
			grid: { left: 8, right: 8, top: 40, bottom: 56, containLabel: true },
			dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 8, height: 22 }],
			xAxis: { type: 'time' },
			yAxis: { type: 'value', axisLabel: { formatter: (v) => 'US$' + compact(v) } },
			series: [
				{
					name: 'Portfolio',
					type: 'line',
					symbol: 'none',
					data: rows.map((r) => [r.date, r.portfolio_usd]),
					lineStyle: { color: accent, width: 2 },
					itemStyle: { color: accent },
					areaStyle: { color: accent, opacity: 0.08 }
				},
				{
					name: 'Blue-dollar benchmark',
					type: 'line',
					symbol: 'none',
					data: rows.map((r) => [r.date, r.benchmark_usd]),
					lineStyle: { color: soft, width: 1.5, type: 'dashed' },
					itemStyle: { color: soft }
				}
			]
		};
	}
</script>

<svelte:head>
	<title>Dashboard | Blue Ledger</title>
</svelte:head>

{#if error}
	<Status state="error" message={error} />
{:else if !d}
	<Status state="loading" lines={6} />
{:else}
	<div class="page-head">
		<h1>Portfolio on {longDate(summary.valuation_date)}</h1>
		<p>The same holdings priced four ways: in the two legal dollars and in pesos, nominal and real.</p>
	</div>

	<div class="opening">
		<LensBoard totals={d.snapshot.lens_totals} realBaseDate={d.display.lenses?.real_base_date} />

		<section class="result" aria-labelledby="result-h">
			<h2 id="result-h">Since the first contribution</h2>
			<table class="ledger">
				<tbody>
					<tr><td>Invested, at cost</td><td class="num">{usd(summary.invested_usd)}</td></tr>
					<tr><td>Value now</td><td class="num">{usd(summary.current_usd)}</td></tr>
				</tbody>
				<tfoot>
					<tr>
						<td>Gain</td>
						<td class="num" class:pos={summary.gain_usd >= 0} class:neg={summary.gain_usd < 0}>
							{signedUsd(summary.gain_usd)} <span class="muted">({signedPct(summary.gain_pct)})</span>
						</td>
					</tr>
				</tfoot>
			</table>
			{#if lastBench}
				<p class="versus">
					Against buying blue dollars with the same pesos:
					<strong class:pos={lastBench.gap_usd >= 0} class:neg={lastBench.gap_usd < 0}>
						{signedUsd(lastBench.gap_usd)}
					</strong>.
				</p>
			{/if}
			<p class="muted small">Dollar amounts in MEP dollars.</p>
		</section>
	</div>

	<section class="section" aria-labelledby="bench-h">
		<header>
			<div>
				<h2 id="bench-h">Portfolio against the blue dollar</h2>
				<p>Each contribution, had it bought blue dollars on its date, held to today.</p>
			</div>
		</header>
		{#if chartOptions}
			<ChartBox
				options={chartOptions}
				height={360}
				label="Line chart of portfolio value and the blue-dollar benchmark over time, in MEP dollars"
			/>
		{:else}
			<Status state="empty" message="No history yet. A point is added every time prices are fetched." />
		{/if}
	</section>

	<div class="section split">
		<section aria-labelledby="flag-h">
			<h2 id="flag-h">Needs attention</h2>
			{#if flagged.length === 0}
				<p class="muted lead-gap">Every rule in the plan is within its limits.</p>
			{:else}
				<ul class="flags">
					{#each flagged as rule (rule.rule)}
						{@const s = ruleState(rule)}
						<li>
							<span class="tag {s.key}">{s.word}</span>
							<span>{bucketLabel(d.display, rule.bucket, rule.rule)}</span>
						</li>
					{/each}
				</ul>
			{/if}
			<a href="/alerts">Review every rule</a>
		</section>

		<section aria-labelledby="next-h">
			<h2 id="next-h">Next milestone</h2>
			{#if nextMilestone}
				<p class="milestone-name">{nextMilestone.name}</p>
				<p class="muted">
					{usd(nextMilestone.gap_usd)} to go{#if nextMilestone.eta_months != null}, about
						{Math.round(nextMilestone.eta_months)} months at {usd(nextMilestone.savings_rate_usd_mo)} a
						month{/if}.
				</p>
			{:else}
				<p class="muted lead-gap">Every milestone in the plan is complete.</p>
			{/if}
			<a href="/goals">See goals</a>
		</section>
	</div>
{/if}

<style>
	.opening {
		display: grid;
		gap: var(--space-6);
		margin-top: var(--space-5);
	}

	@media (min-width: 60rem) {
		.opening {
			grid-template-columns: 3fr 2fr;
			align-items: start;
		}
	}

	.result {
		display: grid;
		gap: var(--space-3);
		align-content: start;
	}

	.versus {
		margin-top: var(--space-2);
	}

	.split {
		display: grid;
		gap: var(--space-6);
	}

	@media (min-width: 48rem) {
		.split {
			grid-template-columns: 1fr 1fr;
		}
	}

	.split section {
		display: grid;
		gap: var(--space-3);
		align-content: start;
		padding-top: var(--space-4);
		border-top: 2px solid var(--ink);
	}

	.split a {
		justify-self: start;
	}

	.flags {
		display: grid;
		gap: var(--space-2);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.flags li {
		display: flex;
		align-items: baseline;
		gap: var(--space-3);
	}

	.milestone-name {
		font-size: var(--step-1);
		font-weight: 600;
	}
</style>
