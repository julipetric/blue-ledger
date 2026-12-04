<script>
	// Holdings: composition by broker and position, the history of every instrument, and the
	// positions as a ledger. Instrument labels and colours come from /api/display
	// (`commodities`); an instrument with no entry shows its symbol and a palette colour.
	import { onMount } from 'svelte';
	import { getAll } from '$lib/api.js';
	import { token, seriesColors, mix, trailingWindow } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { money, amount, units, pct, compact, typeLabel, commodityLabel, planningLens, lensOf } from '$lib/format.js';
	import ChartBox from '$lib/components/ChartBox.svelte';
	import Status from '$lib/components/Status.svelte';

	let d = $state(null);
	let error = $state(null);
	let lens = $state(null); // composition: a lens id
	let historyMode = $state(null); // a lens id, or 'units'

	onMount(async () => {
		try {
			d = await getAll(['holdings', 'holdings/treemap', 'holdings/history', 'display']);
			lens = planningLens(d.display).id;
			historyMode = lens;
		} catch (e) {
			error = e.message;
		}
	});

	let lenses = $derived(d?.display.lenses ?? []);
	let planning = $derived(d ? planningLens(d.display) : null);
	let historyModes = $derived([...lenses, { id: 'units', label: 'Units' }]);

	const worth = (v, id) => money(v, lensOf(d.display, id));

	// Positions ledger

	let brokers = $derived(
		(d?.['holdings/treemap'] ?? [])
			.map((b) => ({
				...b,
				children: [...b.children].sort((x, y) => y.values[planning.id] - x.values[planning.id])
			}))
			.sort((x, y) => y.values[planning.id] - x.values[planning.id])
	);
	let positionsTotals = $derived(
		Object.fromEntries(lenses.map((l) => [l.id, brokers.reduce((s, b) => s + (b.values[l.id] ?? 0), 0)]))
	);
	let positionsPlanning = $derived(positionsTotals[planning?.id] ?? 0);

	let types = $derived(
		Object.entries(d?.holdings.by_type ?? {})
			.filter(([, t]) => t.value !== 0)
			.sort(([, a], [, b]) => b.value - a.value)
	);
	let typesTotal = $derived(types.reduce((s, [, t]) => s + t.value, 0));

	// ─── Composition treemap ─────────────────────────────────────────────

	let treemapOptions = $derived(d ? buildTreemap(brokers, lens, theme.current) : null);

	function buildTreemap(groups, mode) {
		const val = (n) => n.values[mode] ?? 0;
		const palette = seriesColors();
		const sheet = token('sheet');
		const paper = token('paper');
		// Positions are tinted from their broker toward the page, so labels use body ink.
		const ink = token('ink');
		const total = groups.reduce((s, b) => s + val(b), 0);
		const data = groups
			.filter((b) => val(b) > 0)
			.map((b, i) => {
				const base = palette[i % palette.length];
				const kids = b.children.filter((c) => val(c) > 0);
				return {
					name: b.name,
					value: val(b),
					// ECharts paints a group's label strip with its border colour.
					itemStyle: { color: base, borderColor: base },
					children: kids.map((c, j) => ({
						name: commodityLabel(d.display, c.commodity),
						value: val(c),
						itemStyle: { color: mix(base, sheet, 0.45 + (0.35 * j) / Math.max(1, kids.length - 1)) },
						position: c
					}))
				};
			});
		return {
			tooltip: {
				formatter: (info) => {
					const share = pct((info.value / total) * 100);
					const c = info.data.position;
					if (!c) return `<strong>${info.name}</strong><br>${worth(info.value, mode)}, ${share}`;
					return `<strong>${info.name}</strong> (${c.commodity})<br>${worth(info.value, mode)}, ${share}<br>${units(c.units)} units`;
				}
			},
			series: [
				{
					type: 'treemap',
					roam: false,
					nodeClick: false,
					breadcrumb: { show: false },
					top: 0,
					left: 0,
					right: 0,
					bottom: 0,
					// Level 0 is the invisible root, level 1 the brokers, level 2 their positions.
					levels: [
						{ itemStyle: { borderColor: paper, borderWidth: 0, gapWidth: 4 } },
						{
							itemStyle: { borderWidth: 2, gapWidth: 1 },
							upperLabel: { show: true, height: 24, color: paper, fontWeight: 650, fontSize: 12 }
						},
						{
							itemStyle: { borderColor: paper, gapWidth: 1 },
							label: {
								color: ink,
								fontSize: 12,
								overflow: 'truncate',
								formatter: (p) => `${p.name}\n${pct((p.value / total) * 100)}`
							}
						}
					],
					data
				}
			]
		};
	}

	// ─── History ─────────────────────────────────────────────────────────

	let historyOptions = $derived(
		d && d['holdings/history'].dates.length > 0 ? buildHistory(d['holdings/history'], historyMode, theme.current) : null
	);

	function buildHistory(hist, mode) {
		const stacked = mode !== 'units';
		const palette = seriesColors();
		const column = (c) => (mode === 'units' ? hist.series[c].units : hist.series[c].values[mode]) ?? [];
		const last = (c) => column(c).at(-1) ?? 0;
		const comms = Object.keys(hist.series)
			.filter((c) => column(c).some((v) => v != null && v > 0))
			.sort((a, b) => (stacked ? last(b) - last(a) : a.localeCompare(b)));
		const [startValue, endValue] = trailingWindow(hist.dates[0], hist.dates.at(-1), 2);
		const symbol = mode === 'units' ? '' : (lensOf(d.display, mode)?.symbol ?? '');
		const fmt = (v) => symbol + compact(v);
		return {
			tooltip: {
				trigger: 'axis',
				order: 'valueDesc',
				valueFormatter: (v) => (v == null ? '—' : mode === 'units' ? units(v) : worth(v, mode))
			},
			legend: { type: 'scroll', top: 0, left: 0, itemWidth: 14 },
			grid: { left: 8, right: 8, top: 40, bottom: 56, containLabel: true },
			dataZoom: [
				{ type: 'inside', startValue, endValue },
				{ type: 'slider', bottom: 8, height: 22, startValue, endValue }
			],
			xAxis: { type: 'time' },
			yAxis: { type: 'value', axisLabel: { formatter: fmt } },
			series: comms.map((c, i) => {
				const color = d.display.commodities?.[c]?.color ?? palette[i % palette.length];
				return {
					name: commodityLabel(d.display, c),
					type: 'line',
					stack: stacked ? 'total' : undefined,
					symbol: 'none',
					lineStyle: { width: stacked ? 0.5 : 1.5, color },
					itemStyle: { color },
					areaStyle: stacked ? { opacity: 0.8, color } : undefined,
					data: column(c).map((v, k) => [hist.dates[k], v])
				};
			})
		};
	}
</script>

<svelte:head>
	<title>Holdings | Blue Ledger</title>
</svelte:head>

{#if error}
	<Status state="error" message={error} />
{:else if !d}
	<Status state="loading" lines={8} />
{:else}
	<div class="page-head">
		<h1>Holdings</h1>
		<p>What is held, at which broker, and how each position has grown.</p>
	</div>

	<section class="section" aria-labelledby="comp-h">
		<header>
			<div>
				<h2 id="comp-h">Composition</h2>
				<p>Each block is a broker; each tile a position, sized by value.</p>
			</div>
			<div class="segmented" role="group" aria-label="Composition currency">
				{#each lenses as l}
					<button type="button" aria-pressed={lens === l.id} onclick={() => (lens = l.id)}>{l.label}</button>
				{/each}
			</div>
		</header>
		{#if brokers.length > 0}
			<ChartBox options={treemapOptions} height={420} label="Treemap of positions grouped by broker" />
		{:else}
			<Status state="empty" message="No positions yet. Record a buy to see it here." />
		{/if}
	</section>

	<section class="section" aria-labelledby="hist-h">
		<header>
			<div>
				<h2 id="hist-h">Over time</h2>
				<p>Stacked value of every instrument, or units held. Drag the slider for the full history.</p>
			</div>
			<div class="segmented" role="group" aria-label="History measure">
				{#each historyModes as m}
					<button type="button" aria-pressed={historyMode === m.id} onclick={() => (historyMode = m.id)}>
						{m.label}
					</button>
				{/each}
			</div>
		</header>
		{#if historyOptions}
			<ChartBox options={historyOptions} height={380} label="Area chart of holdings value by instrument over time" />
		{:else}
			<Status state="empty" message="No price history yet. It grows every time prices are fetched." />
		{/if}
	</section>

	{#if brokers.length > 0}
		<section class="section" aria-labelledby="pos-h">
			<h2 id="pos-h">Positions</h2>
			<p>Every position by broker, valued in each lens.</p>
			<div class="table-scroll">
				<table class="ledger positions">
					<thead>
						<tr>
							<th>Instrument</th>
							<th class="num">Units</th>
							{#each lenses as l, i (l.id)}
								<th class="num" class:extra={i > 0}>{l.label}</th>
							{/each}
							<th class="num">Share</th>
						</tr>
					</thead>
					{#each brokers as b (b.name)}
						<tbody>
							<tr class="group">
								<th scope="rowgroup" colspan="2">{b.name}</th>
								{#each lenses as l, i (l.id)}
									<td class="num" class:extra={i > 0}>{amount(b.values[l.id])}</td>
								{/each}
								<td class="num">{pct((b.values[planning.id] / positionsPlanning) * 100)}</td>
							</tr>
							{#each b.children as c (c.account)}
								<tr>
									<td>
										{commodityLabel(d.display, c.commodity)}
										<span class="muted small">{c.commodity}</span>
									</td>
									<td class="num">{units(c.units)}</td>
									{#each lenses as l, i (l.id)}
										<td class="num" class:extra={i > 0}>{amount(c.values[l.id])}</td>
									{/each}
									<td class="num muted">{pct((c.values[planning.id] / positionsPlanning) * 100)}</td>
								</tr>
							{/each}
						</tbody>
					{/each}
					<tfoot>
						<tr>
							<td colspan="2">Total positions</td>
							{#each lenses as l, i (l.id)}
								<td class="num" class:extra={i > 0}>{amount(positionsTotals[l.id])}</td>
							{/each}
							<td class="num">100.0%</td>
						</tr>
					</tfoot>
				</table>
			</div>
		</section>
	{/if}

	{#if types.length > 0}
		<section class="section narrow" aria-labelledby="type-h">
			<h2 id="type-h">By instrument type</h2>
			<p>Every account, cash included, in {planning.label}.</p>
			<table class="ledger">
				<thead>
					<tr><th>Type</th><th class="num">{planning.symbol}</th><th class="num">Share</th></tr>
				</thead>
				<tbody>
					{#each types as [type, t] (type)}
						<tr>
							<td>{typeLabel(d.display, type)}</td>
							<td class="num">{amount(t.value)}</td>
							<td class="num">{pct((t.value / typesTotal) * 100)}</td>
						</tr>
					{/each}
				</tbody>
				<tfoot>
					<tr><td>Total</td><td class="num">{amount(typesTotal)}</td><td class="num">100.0%</td></tr>
				</tfoot>
			</table>
		</section>
	{/if}
{/if}

<style>
	.section > p {
		margin: var(--space-1) 0 var(--space-4);
		color: var(--ink-soft);
	}

	.positions {
		min-width: 30rem;
	}

	/* Narrow screens keep the planning lens column; the others stay in the composition chart. */
	@media (max-width: 40rem) {
		.positions .extra {
			display: none;
		}
	}

	.positions .group th,
	.positions .group td {
		padding-top: var(--space-5);
		font-weight: 650;
		border-bottom-color: var(--rule-strong);
	}

	.positions .group th {
		font-size: var(--step-0);
		color: var(--ink);
	}

	.positions td:first-child {
		padding-left: var(--space-4);
	}

	.positions tfoot td:first-child {
		padding-left: 0;
	}

	.narrow {
		max-width: 32rem;
	}
</style>
