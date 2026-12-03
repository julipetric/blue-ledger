<script>
	// Holdings tab: composition treemap, evolution area chart and per-broker / per-type tables.
	// Instrument labels and colors come from /api/display (`commodities`); an instrument with
	// no entry uses its commodity symbol and the chart's default palette.
	import { onMount } from 'svelte';
	import { Chart } from 'svelte-echarts';
	import { echartInit } from '$lib/charts.js';
	import { getJson } from '$lib/api.js';
	import { usd, typeLabel } from '$lib/format.js';

	let holdings = $state(null);
	let treemap = $state(null);
	let history = $state(null);
	let display = $state(null);
	let error = $state(null);
	let loading = $state(true);

	let treemapMode = $state('usdmep'); // 'usdmep' | 'ars'
	let areaMode = $state('usdmep');    // 'units' | 'ars' | 'usdmep'

	onMount(async () => {
		try {
			[holdings, treemap, history, display] = await Promise.all([
				getJson('holdings'),
				getJson('holdings/treemap'),
				getJson('holdings/history'),
				getJson('display')
			]);
		} catch (e) {
			error = e.message;
		} finally {
			loading = false;
		}
	});

	// Tables

	let byBroker = $derived(
		holdings
			? Object.entries(holdings.by_broker).sort(([, a], [, b]) => b.usd - a.usd)
			: []
	);

	let byType = $derived(
		holdings
			? Object.entries(holdings.by_type)
					.filter(([, data]) => data.usd !== 0)
					.sort(([, a], [, b]) => b.usd - a.usd)
			: []
	);

	// Treemap

	// Pastel palette for broker tiles, ordered warm and cool alternately so adjacent tiles
	// differ in hue.
	const BROKER_PALETTE = [
		'#8aadf4', // Blue
		'#f5a97f', // Peach
		'#a6da95', // Green
		'#ed8796', // Red
		'#8bd5ca', // Teal
		'#eed49f', // Yellow
		'#c6a0f6', // Mauve
		'#91d7e3', // Sky
		'#f5bde6', // Pink
		'#7dc4e4', // Sapphire
		'#ee99a0', // Maroon
		'#b7bdf8', // Lavender
		'#f0c6c6', // Flamingo
		'#f4dbd6', // Rosewater
	];

	let treemapOptions = $derived(buildTreemapOptions(treemap, treemapMode));

	function fmtUnitsShort(comm, val) {
		if (val == null) return '';
		if (val >= 1e6) return `${(val / 1e6).toFixed(2)}M u.`;
		if (val >= 1000) return `${Math.round(val).toLocaleString('en-US')} u.`;
		if (val >= 10) return `${val.toFixed(2)} u.`;
		return `${val.toFixed(4)} u.`;
	}

	// Mix a hex color toward white by `factor` (0 = original, 1 = white).
	function lighten(hex, factor) {
		const r = parseInt(hex.slice(1, 3), 16);
		const g = parseInt(hex.slice(3, 5), 16);
		const b = parseInt(hex.slice(5, 7), 16);
		return `rgb(${Math.round(r + (255 - r) * factor)},${Math.round(g + (255 - g) * factor)},${Math.round(b + (255 - b) * factor)})`;
	}

	function buildTreemapOptions(data, mode) {
		if (!data || data.length === 0) return {};

		const valKey = mode === 'ars' ? 'value_ars' : 'value_usdmep';
		const total = data.reduce((s, b) => s + (b[valKey] ?? 0), 0);

		const formatVal = (v) =>
			mode === 'ars'
				? `$${Math.round(v).toLocaleString('en-US')} ARS`
				: `USD ${Math.round(v).toLocaleString('en-US')}`;

		// Every node carries an explicit color so ECharts does not cycle its palette per depth.
		// Within a broker, children are sorted by value descending and spread across a
		// lightness range so each account gets a distinct shade.
		const echartData = data
			.filter((b) => (b[valKey] ?? 0) > 0)
			.map((broker, i) => {
				const base = BROKER_PALETTE[i % BROKER_PALETTE.length];
				const kids = broker.children
					.filter((c) => (c[valKey] ?? 0) > 0)
					.sort((a, b) => (b[valKey] ?? 0) - (a[valKey] ?? 0));
				const n = kids.length;
				return {
					name: broker.name,
					value: broker[valKey] ?? 0,
					itemStyle: { color: base },
					children: kids.map((child, j) => ({
						name: child.name,
						value: child[valKey] ?? 0,
						// largest child = base color, smaller = progressively lighter
						itemStyle: { color: lighten(base, n > 1 ? (j / (n - 1)) * 0.38 : 0.15) },
						_account: child.account,
						_comm: child.commodity,
						_units: child.units,
						_ars: child.value_ars,
						_usd: child.value_usdmep
					}))
				};
			});

		// Dark slate text reads well on the pastel tiles.
		const labelColor = '#5c5f77';

		return {
			tooltip: {
				formatter: (info) => {
					const val = info.value;
					const pct = ((val / total) * 100).toFixed(1);
					const d = info.data;
					if (d._account) {
						const unitsStr =
							d._units != null
								? `<br><span style="color:#888">${fmtUnitsShort(d._comm, d._units)} ${d._comm}</span>`
								: '';
						const otherLens =
							mode === 'usdmep' && d._ars != null
								? `<br><span style="color:#aaa;font-size:0.82em">$${Math.round(d._ars).toLocaleString('en-US')} ARS</span>`
								: mode === 'ars' && d._usd != null
									? `<br><span style="color:#aaa;font-size:0.82em">USD ${Math.round(d._usd).toLocaleString('en-US')}</span>`
									: '';
						return `<strong>${d._account}</strong><br><strong>${formatVal(val)}</strong> (${pct}%)${unitsStr}${otherLens}`;
					}
					return `<strong>${info.name}</strong><br><strong>${formatVal(val)}</strong> (${pct}%)`;
				}
			},
			series: [
				{
					type: 'treemap',
					roam: false,
					nodeClick: false,
					breadcrumb: { show: false },
					width: '100%',
					height: '100%',
					squareRatio: 0.65,
					// Colors are set per node above; no series-level palette.
					levels: [
						{
							// depth 0 — broker groups
							itemStyle: { borderWidth: 4, gapWidth: 4, borderColor: '#eff1f5' },
							upperLabel: {
								show: true,
								height: 26,
								fontSize: 11,
								fontWeight: 'bold',
								color: labelColor,
								overflow: 'truncate'
							}
						},
						{
							// depth 1 — individual accounts
							itemStyle: { gapWidth: 2, borderColor: '#eff1f5', borderWidth: 1 },
							label: {
								fontSize: 11,
								color: labelColor,
								overflow: 'truncate',
								formatter: ({ name, data: d }) => {
									if (!d || d._units == null) return name;
									return name + '\n' + fmtUnitsShort(d._comm, d._units);
								}
							}
						}
					],
					data: echartData
				}
			]
		};
	}

	// Area chart

	const commColor = (comm) => display?.commodities?.[comm]?.color ?? undefined;
	const commLabel = (comm) => display?.commodities?.[comm]?.label ?? comm;

	function formatUnits(comm, val) {
		if (val == null) return '—';
		if (val < 10) return val.toFixed(4);
		if (val < 1000) return val.toFixed(2);
		return Math.round(val).toLocaleString('en-US');
	}

	let areaOptions = $derived(buildAreaOptions(history, areaMode));

	function buildAreaOptions(hist, mode) {
		if (!hist || hist.dates.length === 0) return {};
		const isStacked = mode !== 'units';

		let comms = Object.keys(hist.series).filter((c) =>
			hist.series[c][mode].some((v) => v != null && v > 0)
		);

		if (isStacked) {
			comms = comms.sort((a, b) => {
				const lastA = hist.series[a][mode].at(-1) ?? 0;
				const lastB = hist.series[b][mode].at(-1) ?? 0;
				return lastB - lastA;
			});
		} else {
			comms = comms.sort();
		}

		const series = comms.map((comm) => ({
			name: commLabel(comm),
			type: 'line',
			stack: isStacked ? 'total' : undefined,
			areaStyle: isStacked ? { opacity: 0.85 } : { opacity: 0.25 },
			smooth: false,
			symbol: 'circle',
			symbolSize: 5,
			itemStyle: { color: commColor(comm) },
			lineStyle: { color: commColor(comm) },
			data: hist.series[comm][mode].map((v, i) => [
				hist.dates[i],
				v != null ? Math.round(v * 100) / 100 : null
			]),
			connectNulls: false
		}));

		// Default zoom window: trailing 1 year (slider still allows dragging out to full history).
		const lastDate  = new Date(hist.dates[hist.dates.length - 1]);
		const startDate = new Date(lastDate);
		startDate.setFullYear(startDate.getFullYear() - 1);
		const firstDate = new Date(hist.dates[0]);
		const startValue = (startDate < firstDate ? firstDate : startDate).getTime();

		const yFmt =
			mode === 'ars'
				? (v) => (v >= 1e6 ? `$${(v / 1e6).toFixed(1)}M` : v >= 1e3 ? `$${(v / 1e3).toFixed(0)}k` : `$${v}`)
				: mode === 'usdmep'
					? (v) =>
							v >= 1e6 ? `USD ${(v / 1e6).toFixed(2)}M` : v >= 1e3 ? `USD ${(v / 1e3).toFixed(0)}k` : `USD ${v}`
					: (v) => v.toLocaleString('en-US');

		return {
			tooltip: {
				trigger: 'axis',
				axisPointer: { type: 'cross', label: { show: false } },
				formatter: (params) => {
					const date = new Date(params[0]?.axisValue).toISOString().slice(0, 10);
					const dateIdx = hist.dates.indexOf(date);
					let html = `<strong>${date}</strong><br>`;
					for (const p of params) {
						const val = p.value?.[1];
						if (val == null) continue;
						const comm = comms[p.seriesIndex];
						const unitsVal = hist.series[comm].units[dateIdx];
						let valStr =
							mode === 'ars'
								? `$${Math.round(val).toLocaleString('en-US')} ARS`
								: mode === 'usdmep'
									? `USD ${Math.round(val).toLocaleString('en-US')}`
									: formatUnits(comm, val);
						let unitNote =
							mode !== 'units' && unitsVal != null
								? ` <span style="color:#888;font-size:0.85em">(${formatUnits(comm, unitsVal)} u.)</span>`
								: '';
						html += `${p.marker}${p.seriesName}: <strong>${valStr}</strong>${unitNote}<br>`;
					}
					return html;
				}
			},
			legend: { type: 'scroll', bottom: 0, textStyle: { fontSize: 11 } },
			dataZoom: [
				{ type: 'inside', startValue, endValue: lastDate.getTime() },
				{ type: 'slider', bottom: 22, startValue, endValue: lastDate.getTime() }
			],
			grid: { left: '2%', right: '2%', bottom: '18%', top: '3%', containLabel: true },
			xAxis: { type: 'time', axisLabel: { fontSize: 11 } },
			yAxis: { type: 'value', axisLabel: { formatter: yFmt, fontSize: 11 } },
			series
		};
	}
</script>

<svelte:head>
	<title>Holdings - Blue Ledger</title>
</svelte:head>

{#if loading}
	<p class="status">Loading holdings...</p>
{:else if error}
	<p class="status error">Error: {error}</p>
{:else}
	<!-- Treemap: current composition -->
	<div class="chart-section">
		<div class="chart-header">
			<h2>Portfolio composition</h2>
			<div class="toggle-group" role="group">
				<button class="toggle-btn" class:active={treemapMode === 'usdmep'} onclick={() => (treemapMode = 'usdmep')}>
					USD MEP
				</button>
				<button class="toggle-btn" class:active={treemapMode === 'ars'} onclick={() => (treemapMode = 'ars')}>
					ARS
				</button>
			</div>
		</div>
		{#if treemap && treemap.length > 0}
			<div class="chart-wrap">
				<Chart init={echartInit} options={treemapOptions} style="height: 420px" />
			</div>
		{:else}
			<p class="status">No composition data.</p>
		{/if}
	</div>

	<!-- Area chart: history -->
	<div class="chart-section">
		<div class="chart-header">
			<h2>Holdings over time</h2>
			<div class="toggle-group" role="group">
				<button class="toggle-btn" class:active={areaMode === 'units'} onclick={() => (areaMode = 'units')}>
					Units
				</button>
				<button class="toggle-btn" class:active={areaMode === 'ars'} onclick={() => (areaMode = 'ars')}>
					ARS
				</button>
				<button class="toggle-btn" class:active={areaMode === 'usdmep'} onclick={() => (areaMode = 'usdmep')}>
					USD MEP
				</button>
			</div>
		</div>
		{#if history && history.dates.length > 0}
			<div class="chart-wrap">
				<Chart init={echartInit} options={areaOptions} style="height: 360px" />
			</div>
			{#if areaMode !== 'units'}
				<p class="chart-note">Hover for the unit count.</p>
			{/if}
		{:else}
			<p class="status">No history yet.</p>
		{/if}
	</div>

	<!-- By broker -->
	<h2>Holdings by broker</h2>
	{#if byBroker.length === 0}
		<p class="status">No holdings found.</p>
	{:else}
		{#each byBroker as [broker, data]}
			<section class="group-section">
				<div class="group-header">
					<span class="group-name">{broker}</span>
					<span class="group-total">{usd(data.usd)}</span>
				</div>
				<table>
					<thead><tr><th>Account</th></tr></thead>
					<tbody>
						{#each data.accounts as acct}
							<tr><td>{acct}</td></tr>
						{/each}
					</tbody>
				</table>
			</section>
		{/each}
	{/if}

	<!-- By instrument type -->
	<h2 class="section-heading">Holdings by instrument type</h2>
	{#if byType.length === 0}
		<p class="status">No holdings by instrument type found.</p>
	{:else}
		{#each byType as [type, data]}
			<section class="group-section type-section">
				<div class="group-header">
					<span class="group-name">{typeLabel(display, type)}</span>
					<span class="group-total">{usd(data.usd)}</span>
				</div>
				<table>
					<thead><tr><th>Account</th></tr></thead>
					<tbody>
						{#each data.accounts as acct}
							<tr><td>{acct}</td></tr>
						{/each}
					</tbody>
				</table>
			</section>
		{/each}
	{/if}
{/if}

<style>
	h2 { margin-bottom: 1.5rem; color: #1a1a2e; }
	.section-heading { margin-top: 2.5rem; margin-bottom: 1.5rem; }

	.status { color: #666; font-style: italic; }
	.status.error { color: #c0392b; font-style: normal; }

	/* Chart sections */
	.chart-section { margin-bottom: 2.5rem; }

	.chart-header {
		display: flex;
		align-items: center;
		justify-content: space-between;
		margin-bottom: 0.75rem;
		flex-wrap: wrap;
		gap: 0.75rem;
	}
	.chart-header h2 { margin: 0; }

	.toggle-group {
		display: flex;
		border: 1px solid #d0d8e4;
		border-radius: 6px;
		overflow: hidden;
	}
	.toggle-btn {
		padding: 0.35rem 0.9rem;
		font-size: 0.82rem;
		font-weight: 600;
		border: none;
		background: #fff;
		color: #555;
		cursor: pointer;
		transition: background 0.15s, color 0.15s;
		border-right: 1px solid #d0d8e4;
	}
	.toggle-btn:last-child { border-right: none; }
	.toggle-btn:hover { background: #eef3f8; }
	.toggle-btn.active { background: #2980b9; color: #fff; }

	.chart-wrap {
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 0.75rem;
		background: #fff;
	}

	.chart-note {
		font-size: 0.78rem;
		color: #888;
		margin-top: 0.4rem;
		text-align: right;
	}

	/* Tables */
	.group-section {
		margin-bottom: 2rem;
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		overflow: hidden;
	}
	.type-section { border-color: #c8d8e8; }

	.group-header {
		display: flex;
		justify-content: space-between;
		align-items: center;
		padding: 0.75rem 1rem;
		background: #f0f4f8;
		border-bottom: 1px solid #e0e0e0;
	}
	.type-section .group-header { background: #e8f0f8; border-color: #c8d8e8; }

	.group-name { font-weight: 700; font-size: 1rem; color: #1a1a2e; }
	.group-total { font-weight: 700; font-size: 1rem; color: #2c3e50; font-variant-numeric: tabular-nums; }

	table { width: 100%; border-collapse: collapse; }
	thead th {
		text-align: left;
		padding: 0.5rem 1rem;
		font-size: 0.75rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
		color: #888;
		background: #fafafa;
		border-bottom: 1px solid #e0e0e0;
	}
	tbody td {
		padding: 0.5rem 1rem;
		font-size: 0.85rem;
		color: #333;
		border-bottom: 1px solid #f0f0f0;
		font-family: 'Courier New', monospace;
	}
	tbody tr:last-child td { border-bottom: none; }
</style>
