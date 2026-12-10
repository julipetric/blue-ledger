<script>
	// One chart, themed from the design tokens. ECharts takes a theme only at init, so the
	// chart is re-created whenever the theme or the language changes. `label` names the chart for assistive
	// technology; the figures it shows are also given in text or tables on each page.
	import { Chart } from 'svelte-echarts';
	import { echartInit, chartTheme } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { i18n } from '$lib/i18n.svelte.js';

	let { options, height = 320, label } = $props();
</script>

<div class="chart" role="img" aria-label={label} style="height: {height}px">
	{#key `${theme.current}:${i18n.locale}`}
		<Chart init={echartInit} theme={chartTheme()} {options} />
	{/key}
</div>

<style>
	.chart {
		width: 100%;
		min-width: 0;
		overflow: hidden;
	}
</style>
