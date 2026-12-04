<script>
	// Dashboard: the portfolio in each configured lens, the running result since the first
	// contribution, the portfolio against the configured benchmark, and what the plan flags.
	// The benchmark series is what the same contributions would be worth had they followed
	// the benchmark (display.benchmark) from each contribution date; values are in the
	// planning lens.
	import { onMount } from 'svelte';
	import { getAll } from '$lib/api.js';
	import { token } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { money, signedMoney, signedPct, longDate, compact, bucketLabel, ruleState, planningLens } from '$lib/format.js';
	import LensBoard from '$lib/components/LensBoard.svelte';
	import ChartBox from '$lib/components/ChartBox.svelte';
	import Status from '$lib/components/Status.svelte';

	let d = $state(null);
	let error = $state(null);

	onMount(async () => {
		try {
			d = await getAll(['snapshot', 'benchmark', 'display']);
		} catch (e) {
			error = e.message;
		}
	});

	let summary = $derived(d?.snapshot.summary);
	let lastBench = $derived(d?.benchmark.at(-1));
	let flagged = $derived((d?.snapshot.drift ?? []).filter((r) => !r.suspended && r.state !== 'ok'));
	let lens = $derived(d ? planningLens(d.display) : null);
	let goals = $derived(d?.snapshot.goals);
	let nextGoal = $derived(goals?.goals.find((g) => !g.done));
	let benchLabel = $derived(d?.display.benchmark?.label ?? 'Benchmark');

	let chartOptions = $derived(d && d.benchmark.length > 0 ? benchmarkOptions(d.benchmark, theme.current, lens, benchLabel) : null);

	function benchmarkOptions(rows, _theme, lens, benchLabel) {
		const accent = token('accent');
		const soft = token('ink-soft');
		return {
			tooltip: {
				trigger: 'axis',
				valueFormatter: (v) => money(v, lens)
			},
			legend: { top: 0, left: 0, itemWidth: 18 },
			grid: { left: 8, right: 8, top: 40, bottom: 56, containLabel: true },
			dataZoom: [{ type: 'inside' }, { type: 'slider', bottom: 8, height: 22 }],
			xAxis: { type: 'time' },
			yAxis: { type: 'value', axisLabel: { formatter: (v) => lens.symbol + compact(v) } },
			series: [
				{
					name: 'Portfolio',
					type: 'line',
					symbol: 'none',
					data: rows.map((r) => [r.date, r.portfolio]),
					lineStyle: { color: accent, width: 2 },
					itemStyle: { color: accent },
					areaStyle: { color: accent, opacity: 0.08 }
				},
				{
					name: benchLabel,
					type: 'line',
					symbol: 'none',
					data: rows.map((r) => [r.date, r.benchmark]),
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
		<p>The same holdings priced in {d.display.lenses.map((l) => l.label).join(', ')}.</p>
	</div>

	<div class="opening">
		<LensBoard totals={d.snapshot.lens_totals} lenses={d.display.lenses} />

		<section class="result" aria-labelledby="result-h">
			<h2 id="result-h">Since the first contribution</h2>
			<table class="ledger">
				<tbody>
					<tr><td>Invested, at cost</td><td class="num">{money(summary.invested, lens)}</td></tr>
					<tr><td>Value now</td><td class="num">{money(summary.current, lens)}</td></tr>
				</tbody>
				<tfoot>
					<tr>
						<td>Gain</td>
						<td class="num" class:pos={summary.gain >= 0} class:neg={summary.gain < 0}>
							{signedMoney(summary.gain, lens)} <span class="muted">({signedPct(summary.gain_pct)})</span>
						</td>
					</tr>
				</tfoot>
			</table>
			{#if lastBench}
				<p class="versus">
					Against {benchLabel}:
					<strong class:pos={lastBench.gap >= 0} class:neg={lastBench.gap < 0}>
						{signedMoney(lastBench.gap, lens)}
					</strong>.
				</p>
			{/if}
			<p class="muted small">Amounts in {lens.label}.</p>
		</section>
	</div>

	<section class="section" aria-labelledby="bench-h">
		<header>
			<div>
				<h2 id="bench-h">Portfolio against {benchLabel}</h2>
				<p>Each contribution, had it followed {benchLabel} from its date, held to today.</p>
			</div>
		</header>
		{#if chartOptions}
			<ChartBox
				options={chartOptions}
				height={360}
				label="Line chart of portfolio value and the {benchLabel} benchmark over time, in {lens.label}"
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
			<h2 id="next-h">Next goal</h2>
			{#if nextGoal}
				<p class="goal-name">{nextGoal.name}</p>
				<p class="muted">
					{money(nextGoal.gap, lens)} to go{#if nextGoal.eta_months != null}, about
						{Math.round(nextGoal.eta_months)} months at {money(goals.savings_per_month, lens)} a
						month{/if}.
				</p>
			{:else if goals?.goals.length}
				<p class="muted lead-gap">Every goal is reached.</p>
			{:else}
				<p class="muted lead-gap">No goals are set.</p>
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

	.goal-name {
		font-size: var(--step-1);
		font-weight: 600;
	}
</style>
