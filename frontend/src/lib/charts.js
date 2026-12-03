/**
 * ECharts setup: registers the chart types and components the app uses (a tree-shaken
 * bundle) once at module load and re-exports `init` for the svelte-echarts Chart component.
 *
 * Usage in a Svelte file:
 *   import { Chart } from 'svelte-echarts';
 *   import { echartInit } from '$lib/charts.js';
 *   <Chart init={echartInit} {options} style="height: 300px" />
 */

import { init, use } from 'echarts/core';
import { PieChart, BarChart, LineChart, TreemapChart } from 'echarts/charts';
import {
	TooltipComponent,
	LegendComponent,
	GridComponent,
	DataZoomComponent
} from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

use([
	PieChart,
	BarChart,
	LineChart,
	TreemapChart,
	TooltipComponent,
	LegendComponent,
	GridComponent,
	DataZoomComponent,
	CanvasRenderer
]);

export { init as echartInit };
