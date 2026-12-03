<script>
	// Dashboard: headline KPIs from the snapshot summary and the portfolio-versus-benchmark
	// chart. The benchmark is what the contributed pesos would be worth if kept in informal
	// (blue) dollars; the gap is portfolio minus benchmark.
	import { onMount } from 'svelte';
	import { Chart } from 'svelte-echarts';
	import { echartInit } from '$lib/charts.js';
	import { getJson } from '$lib/api.js';
	import { usd, signedPct } from '$lib/format.js';

	let snapshot = $state(null);
	let benchmark = $state(null);
	let error = $state(null);
	let loading = $state(true);

	onMount(async () => {
		try {
			[snapshot, benchmark] = await Promise.all([getJson('snapshot'), getJson('benchmark')]);
		} catch (e) {
			error = e.message;
		} finally {
			loading = false;
		}
	});

	let chartOptions = $derived(buildBenchmarkOptions(benchmark));

	function buildBenchmarkOptions(data) {
		if (!data || data.length === 0) return {};
		const portfolioVals = data.map(d => [d.date, d.portfolio_usd]);
		const benchVals = data.map(d => [d.date, d.benchmark_usd]);
		const gapVals = data.map(d => [d.date, d.gap_usd]);

		// Default zoom window: trailing 1 year (slider still allows dragging out to full history).
		const lastDate  = new Date(data[data.length - 1].date);
		const startDate = new Date(lastDate);
		startDate.setFullYear(startDate.getFullYear() - 1);
		const firstDate = new Date(data[0].date);
		const startValue = (startDate < firstDate ? firstDate : startDate).getTime();
		// Pad the zoom end past the last point so it isn't clipped/unhoverable at the chart edge.
		const endValue = lastDate.getTime() + 24 * 60 * 60 * 1000;

		return {
			tooltip:  { trigger: 'axis', axisPointer: { type: 'cross' } },
			legend:   { data: ['Portfolio USD MEP', 'Blue-dollar benchmark', 'Gap'] },
			dataZoom: [
				{ type: 'inside', startValue, endValue },
				{ type: 'slider', bottom: 0, startValue, endValue }
			],
			grid:     { left: '2%', right: '2%', bottom: '15%', containLabel: true },
			xAxis:    { type: 'time', axisLabel: { rotate: 45, fontSize: 10 } },
			yAxis:    { type: 'value', axisLabel: { formatter: v => `$${Math.round(v).toLocaleString('en-US')}` } },
			series: [
				{ name: 'Portfolio USD MEP', type: 'line', data: portfolioVals,
				  lineStyle: { color: '#2980b9' }, symbol: 'none', smooth: false },
				{ name: 'Blue-dollar benchmark', type: 'line', data: benchVals,
				  lineStyle: { color: '#e67e22', type: 'dashed' }, symbol: 'none', smooth: false },
				{ name: 'Gap', type: 'bar',  data: gapVals,
				  itemStyle: { color: (params) => params.value[1] >= 0 ? '#27ae60' : '#c0392b' } }
			]
		};
	}
</script>

<svelte:head>
	<title>Dashboard - Blue Ledger</title>
</svelte:head>

{#if loading}
	<p class="status">Loading portfolio data...</p>
{:else if error}
	<p class="status error">Error: {error}</p>
{:else if snapshot}
	<!-- KPI strip: invested / current / gain -->
	<section class="kpi-strip">
		<div class="kpi">
			<span class="label">Invested</span>
			<span class="value">{usd(snapshot.summary?.invested_usd)}</span>
			<span class="sub">cost basis USD MEP</span>
		</div>
		<div class="kpi">
			<span class="label">Current</span>
			<span class="value">{usd(snapshot.summary?.current_usd)}</span>
			<span class="sub">net portfolio value</span>
		</div>
		<div class="kpi" class:positive={snapshot.summary?.gain_usd >= 0} class:negative={snapshot.summary?.gain_usd < 0}>
			<span class="label">Gain</span>
			<span class="value">{usd(snapshot.summary?.gain_usd)}</span>
			<span class="sub">{signedPct(snapshot.summary?.gain_pct)}</span>
		</div>
	</section>

	<!-- Portfolio vs benchmark -->
	<div class="chart-section">
		<div class="chart-header">
			<h2>Portfolio vs blue-dollar benchmark</h2>
		</div>
		{#if benchmark && benchmark.length > 0}
			<div class="chart-wrap">
				<Chart init={echartInit} options={chartOptions} style="height: 400px" />
			</div>
		{:else}
			<p class="status">No history yet.</p>
		{/if}
	</div>
{/if}

<style>
	.status {
		color: #666;
		font-style: italic;
		padding: 1rem 0;
	}

	.status.error {
		color: #c0392b;
		font-style: normal;
	}

	.kpi-strip {
		display: flex;
		gap: 1.5rem;
		margin-bottom: 2rem;
		flex-wrap: wrap;
	}

	.kpi {
		background: #f8f9fa;
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 1.25rem 1.75rem;
		min-width: 180px;
		display: flex;
		flex-direction: column;
		gap: 0.25rem;
	}

	.kpi .label {
		font-size: 0.75rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: #666;
		font-weight: 600;
	}

	.kpi .value {
		font-size: 1.6rem;
		font-weight: 700;
		color: #1a1a2e;
		font-variant-numeric: tabular-nums;
	}

	.kpi .sub {
		font-size: 0.8rem;
		color: #888;
	}

	.kpi.positive .value {
		color: #27ae60;
	}

	.kpi.negative .value {
		color: #c0392b;
	}

	/* Benchmark chart section */
	.chart-section {
		margin-bottom: 2.5rem;
		border-top: 1px solid #e0e0e0;
		padding-top: 1.5rem;
		margin-top: 1.5rem;
	}

	.chart-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 0.75rem;
		flex-wrap: wrap;
		gap: 0.75rem;
	}

	.chart-header h2 {
		margin: 0;
		color: #1a1a2e;
	}

	.chart-wrap {
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 0.75rem;
		background: #fff;
	}
</style>
