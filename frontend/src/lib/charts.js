/**
 * ECharts setup: registers the chart types and components the app uses (a tree-shaken
 * bundle) and builds the chart theme from the page's design tokens.
 *
 * Charts are drawn on canvas, so they cannot read CSS variables themselves; `chartTheme()`
 * reads the tokens of the active theme from <html> and returns an ECharts theme object.
 * Views render charts through $lib/components/ChartBox.svelte, which re-creates the chart
 * when the theme changes.
 */

import { init, use } from 'echarts/core';
import { BarChart, LineChart, TreemapChart } from 'echarts/charts';
import { TooltipComponent, LegendComponent, GridComponent, DataZoomComponent } from 'echarts/components';
import { CanvasRenderer } from 'echarts/renderers';

use([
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

/** The value of one design token on <html>, e.g. token('ink'). */
export function token(name) {
	return getComputedStyle(document.documentElement).getPropertyValue(`--${name}`).trim();
}

/** The series palette of the active theme. */
export function seriesColors() {
	return token('series')
		.split(',')
		.map((c) => c.trim())
		.filter(Boolean);
}

/** ECharts theme object for the active theme. */
export function chartTheme() {
	const ink = token('ink');
	const soft = token('ink-soft');
	const rule = token('rule');
	const strong = token('rule-strong');
	const sheet = token('sheet');
	const accent = token('accent');
	const font = token('font-ui');
	const axis = {
		axisLine: { show: true, lineStyle: { color: strong } },
		axisTick: { show: false },
		axisLabel: { color: soft, fontSize: 11 },
		splitLine: { show: true, lineStyle: { color: rule } }
	};
	return {
		color: seriesColors(),
		backgroundColor: 'transparent',
		textStyle: { fontFamily: font, color: ink },
		legend: { textStyle: { color: soft, fontSize: 12 }, inactiveColor: strong },
		tooltip: {
			backgroundColor: sheet,
			borderColor: strong,
			borderWidth: 1,
			textStyle: { color: ink, fontSize: 12, fontFamily: font },
			extraCssText: 'box-shadow: none; border-radius: 3px;',
			axisPointer: { lineStyle: { color: strong }, crossStyle: { color: strong } }
		},
		timeAxis: { ...axis, splitLine: { show: false } },
		valueAxis: { ...axis, axisLine: { show: false } },
		categoryAxis: { ...axis, splitLine: { show: false } },
		dataZoom: {
			borderColor: rule,
			backgroundColor: 'transparent',
			fillerColor: token('accent-wash'),
			dataBackground: { lineStyle: { color: strong }, areaStyle: { color: rule } },
			selectedDataBackground: { lineStyle: { color: accent }, areaStyle: { color: token('accent-wash') } },
			handleStyle: { color: sheet, borderColor: strong },
			moveHandleStyle: { color: strong },
			textStyle: { color: soft },
			brushSelect: false
		}
	};
}

/** Trailing window for a time axis: [start, end] in ms, clamped to the first date. */
export function trailingWindow(firstIso, lastIso, years = 1) {
	const last = new Date(lastIso);
	const start = new Date(last);
	start.setFullYear(start.getFullYear() - years);
	const first = new Date(firstIso);
	return [Math.max(start.getTime(), first.getTime()), last.getTime()];
}

/** Mix two hex colours: 0 gives `a`, 1 gives `b`. */
export function mix(a, b, f) {
	const p = (h) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));
	const [x, y] = [p(a), p(b)];
	return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * f)).join(',')})`;
}
