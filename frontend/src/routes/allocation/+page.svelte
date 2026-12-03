<script>
	/**
	 * Allocation tab: three donuts (plan bucket, instrument type, broker) and a drift bar per
	 * percentage rule. All figures come from the API; labels and colors come from /api/display.
	 */
	import { onMount } from 'svelte';
	import { Chart } from 'svelte-echarts';
	import { echartInit } from '$lib/charts.js';
	import { getJson } from '$lib/api.js';
	import { usd, bucketLabel, typeLabel } from '$lib/format.js';

	let allocation = $state(null);
	let holdings = $state(null);
	let driftData = $state(null);
	let display = $state(null);
	let error = $state(null);
	let loading = $state(true);

	onMount(async () => {
		try {
			[allocation, holdings, driftData, display] = await Promise.all([
				getJson('allocation'),
				getJson('holdings'),
				getJson('drift'),
				getJson('display')
			]);
		} catch (e) {
			error = e.message;
		} finally {
			loading = false;
		}
	});

	function donut(slices) {
		return {
			tooltip: { trigger: 'item', formatter: (p) => `${p.name}: ${usd(p.value)} (${p.percent}%)` },
			legend: { orient: 'vertical', left: 'left', textStyle: { fontSize: 11 } },
			series: [
				{
					type: 'pie',
					radius: '70%',
					center: ['60%', '50%'],
					data: slices,
					label: { show: false },
					emphasis: { label: { show: true, fontSize: 13, fontWeight: 'bold' } }
				}
			]
		};
	}

	const round2 = (v) => Math.round(v * 100) / 100;

	let bucketDonutOptions = $derived(
		allocation
			? donut(
					Object.entries(allocation)
						.filter(([k, v]) => k !== '_meta' && v.usd > 0)
						.map(([name, v]) => {
							const color = display?.buckets?.[name]?.color;
							return {
								name: bucketLabel(display, name, v.label),
								value: round2(v.usd),
								...(color ? { itemStyle: { color } } : {})
							};
						})
				)
			: {}
	);

	let typeDonutOptions = $derived(
		holdings
			? donut(
					Object.entries(holdings.by_type)
						.filter(([, v]) => v.usd > 0)
						.map(([name, v]) => ({ name: typeLabel(display, name), value: round2(v.usd) }))
				)
			: {}
	);

	let brokerDonutOptions = $derived(
		holdings
			? donut(
					Object.entries(holdings.by_broker)
						.filter(([, v]) => v.usd > 0)
						.map(([name, v]) => ({ name, value: round2(v.usd) }))
				)
			: {}
	);

	// Percentage rules (cap or target range) have a drift in points; USD bands are listed below.
	let pctRules = $derived((driftData ?? []).filter((r) => r.kind !== 'usd_band'));
	let bandRules = $derived((driftData ?? []).filter((r) => r.kind === 'usd_band'));

	let driftBarOptions = $derived.by(() => {
		if (pctRules.length === 0) return {};
		const bars = pctRules.map((r) => ({
			name: bucketLabel(display, r.bucket, r.rule),
			drift: r.drift_pct,
			label: r.label,
			color: r.state === 'soft' ? '#8faabf' : r.drift_pct > 0 ? '#e74c3c' : '#27ae60'
		}));
		return {
			tooltip: { trigger: 'axis', formatter: (p) => `${p[0].name}: ${p[0].value?.toFixed(1)}% drift` },
			xAxis: { type: 'value', axisLabel: { formatter: '{value}%' } },
			yAxis: { type: 'category', data: bars.map((b) => b.name) },
			series: [
				{
					type: 'bar',
					data: bars.map((b) => ({
						value: Math.round(b.drift * 10) / 10,
						itemStyle: { color: b.color }
					})),
					label: { show: true, position: 'right', formatter: (p) => bars[p.dataIndex].label }
				}
			],
			grid: { left: '15%', right: '30%', containLabel: false }
		};
	});
</script>

<svelte:head>
	<title>Allocation - Blue Ledger</title>
</svelte:head>

{#if loading}
	<p class="status">Loading allocation data...</p>
{:else if error}
	<p class="status error">Error: {error}</p>
{:else}
	<h2>Allocation</h2>

	{#if allocation?._meta}
		<p class="meta-caption">
			Net value: <strong>{usd(allocation._meta.net_total_usd)}</strong>
			{#if allocation._meta.leverage_usd > 0}
				(gross: {usd(allocation._meta.gross_total_usd)}, leverage: {usd(allocation._meta.leverage_usd)})
			{/if}
			- USDMEP as of {allocation._meta.valuation_date}
		</p>
	{/if}

	<div class="donuts-row">
		<div class="donut-card">
			<h3>By bucket</h3>
			<Chart init={echartInit} options={bucketDonutOptions} style="height: 280px" />
		</div>
		<div class="donut-card">
			<h3>By instrument type</h3>
			<Chart init={echartInit} options={typeDonutOptions} style="height: 280px" />
		</div>
		<div class="donut-card">
			<h3>By broker</h3>
			<Chart init={echartInit} options={brokerDonutOptions} style="height: 280px" />
		</div>
	</div>

	{#if pctRules.length > 0}
		<h3 class="section-heading">Drift vs targets</h3>
		<p class="drift-note">
			Distance to the rule (actual minus cap, or minus the nearest end of the target range).
			Red bars are above a cap; green bars are under it; blue-grey bars are target ranges, which
			are informational.
		</p>
		<div class="drift-chart">
			<Chart init={echartInit} options={driftBarOptions} style="height: {60 + pctRules.length * 60}px" />
		</div>
	{/if}

	{#each bandRules as rule (rule.rule)}
		<p class="band-note">
			{bucketLabel(display, rule.bucket, rule.rule)}: <strong>{usd(rule.actual_usd)}</strong>
			{#if rule.suspended}
				(band suspended)
			{:else}
				(floor {usd(rule.floor_usd)}, cap {usd(rule.cap_usd)}) - state:
				<span class="state-badge state-{rule.state}">{rule.state}</span>
			{/if}
		</p>
	{/each}
{/if}

<style>
	h2 {
		margin-bottom: 0.5rem;
		color: #1a1a2e;
	}

	h3 {
		margin: 0 0 0.5rem;
		font-size: 0.95rem;
		color: #2c3e50;
		font-weight: 600;
	}

	.section-heading {
		margin-top: 2rem;
		font-size: 1.05rem;
	}

	.status {
		color: #666;
		font-style: italic;
	}

	.status.error {
		color: #c0392b;
		font-style: normal;
	}

	.meta-caption {
		font-size: 0.85rem;
		color: #555;
		margin-bottom: 1.5rem;
	}

	.donuts-row {
		display: flex;
		gap: 1.5rem;
		flex-wrap: wrap;
		margin-bottom: 1.5rem;
	}

	.donut-card {
		flex: 1 1 260px;
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 1rem;
		min-width: 260px;
	}

	.drift-note {
		font-size: 0.8rem;
		color: #666;
		margin-bottom: 0.75rem;
	}

	.drift-chart {
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 1rem;
		margin-bottom: 1rem;
	}

	.band-note {
		font-size: 0.9rem;
		color: #444;
		padding: 0.75rem 1rem;
		background: #f8f8f8;
		border-radius: 6px;
		border: 1px solid #e0e0e0;
	}

	.state-badge {
		display: inline-block;
		padding: 0.1rem 0.5rem;
		border-radius: 4px;
		font-weight: 600;
		font-size: 0.8rem;
		text-transform: uppercase;
	}

	.state-ok {
		background: #d4efdf;
		color: #1e8449;
	}

	.state-warn {
		background: #fdebd0;
		color: #d35400;
	}

	.state-alert {
		background: #fadbd8;
		color: #c0392b;
	}

	.state-soft {
		background: #d6eaf8;
		color: #1a5276;
	}
</style>
