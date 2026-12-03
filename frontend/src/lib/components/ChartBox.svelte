<script>
	// One chart, themed from the design tokens. ECharts takes a theme only at init, so the
	// chart is re-created whenever the theme changes. `label` names the chart for assistive
	// technology; the figures it shows are also given in text or tables on each page.
	import { Chart } from 'svelte-echarts';
	import { echartInit, chartTheme } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';

	let { options, height = 320, label } = $props();
</script>

<div class="chart" role="img" aria-label={label} style="height: {height}px">
	{#key theme.current}
		<Chart init={echartInit} theme={chartTheme()} {options} />
	{/key}
</div>

<style>
	.chart {
		width: 100%;
	}
</style>
