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

/** [r, g, b] of a `#rrggbb` or `rgb(r,g,b)` colour. */
function channels(color) {
	if (color.startsWith('#')) return [1, 3, 5].map((i) => parseInt(color.slice(i, i + 2), 16));
	return color.match(/\d+(\.\d+)?/g).slice(0, 3).map(Number);
}

/** WCAG relative luminance of a colour. */
function luminance(color) {
	const [r, g, b] = channels(color).map((v) => {
		const c = v / 255;
		return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
	});
	return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG contrast ratio between two colours. */
function contrast(a, b) {
	const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
	return (hi + 0.05) / (lo + 0.05);
}

/**
 * The label colour that reads best on a tile of `background`: the theme's text colour for solid
 * accent surfaces (white in light, deep navy in dark) when it reaches 4.5:1 there, otherwise
 * whichever of that and body ink has the higher contrast.
 */
export function labelOn(background) {
	const onAccent = token('on-accent');
	const ink = token('ink');
	if (contrast(onAccent, background) >= 4.5) return onAccent;
	return contrast(ink, background) >= contrast(onAccent, background) ? ink : onAccent;
}

/**
 * Treemap levels for a composition chart: level 0 is the invisible root, level 1 the groups
 * (brokers) with a header strip, level 2 the positions. Tiles are separated by 3px gaps of the
 * panel's sheet colour and rounded; group headers use the group-tile text colour and position
 * labels use body ink, so tile colours lighter than the group colour keep readable labels.
 * `formatter` builds the position label.
 */
export function treemapLevels({ formatter } = {}) {
	const sheet = token('sheet');
	return [
		{ itemStyle: { borderColor: sheet, borderWidth: 0, gapWidth: 3 } },
		{
			itemStyle: { borderWidth: 3, gapWidth: 3, borderRadius: 8 },
			upperLabel: { show: true, height: 28, color: token('on-accent'), fontWeight: 650, fontSize: 13 }
		},
		{
			itemStyle: { borderColor: sheet, borderWidth: 0, gapWidth: 3, borderRadius: 6 },
			label: { color: token('ink'), fontSize: 13, overflow: 'truncate', ...(formatter ? { formatter } : {}) }
		}
	];
}

/** ECharts theme object for the active theme. */
export function chartTheme() {
	const ink = token('ink');
	const soft = token('ink-soft');
	const rule = token('rule');
	const strong = token('rule-strong');
	const sheet = token('sheet');
	const accent = token('accent');
	const wash = token('accent-wash');
	const font = token('font-ui');
	const shadow = token('shadow-panel');
	const axis = {
		axisLine: { show: true, lineStyle: { color: strong } },
		axisTick: { show: false },
		axisLabel: { color: soft, fontSize: 12, margin: 10 },
		// Gridlines are hairlines that recede behind the data.
		splitLine: { show: true, lineStyle: { color: rule, width: 1, opacity: 0.7 } }
	};
	return {
		color: seriesColors(),
		backgroundColor: 'transparent',
		textStyle: { fontFamily: font, color: ink },
		legend: {
			icon: 'roundRect',
			itemWidth: 14,
			itemHeight: 8,
			itemGap: 16,
			textStyle: { color: soft, fontSize: 13, fontFamily: font },
			inactiveColor: strong,
			pageIconColor: accent,
			pageIconInactiveColor: strong,
			pageTextStyle: { color: soft }
		},
		// The tooltip is a small panel: sheet surface, hairline border, rounded, panel shadow.
		tooltip: {
			backgroundColor: sheet,
			borderColor: rule,
			borderWidth: 1,
			padding: [10, 12],
			textStyle: { color: ink, fontSize: 13, fontFamily: font },
			extraCssText: `box-shadow: ${shadow}; border-radius: 10px;`,
			axisPointer: {
				lineStyle: { color: strong, width: 1 },
				crossStyle: { color: strong },
				label: { backgroundColor: ink, color: sheet }
			}
		},
		timeAxis: { ...axis, splitLine: { show: false } },
		valueAxis: { ...axis, axisLine: { show: false } },
		categoryAxis: { ...axis, splitLine: { show: false } },
		// Lines and areas draw 2px strokes with a dot on the hovered point only.
		line: {
			showSymbol: false,
			symbol: 'circle',
			symbolSize: 7,
			smooth: false,
			lineStyle: { width: 2 },
			emphasis: { focus: 'series', lineStyle: { width: 2.5 } }
		},
		bar: {
			barMaxWidth: 32,
			itemStyle: { borderRadius: [4, 4, 0, 0] },
			emphasis: { focus: 'series' }
		},
		treemap: {
			roam: false,
			nodeClick: false,
			breadcrumb: { show: false },
			itemStyle: { borderColor: sheet, borderWidth: 0, gapWidth: 3, borderRadius: 6 },
			label: { fontFamily: font, fontSize: 13 },
			upperLabel: { fontFamily: font }
		},
		dataZoom: {
			borderColor: rule,
			backgroundColor: 'transparent',
			fillerColor: wash,
			dataBackground: { lineStyle: { color: strong }, areaStyle: { color: rule } },
			selectedDataBackground: { lineStyle: { color: accent }, areaStyle: { color: wash } },
			handleStyle: { color: sheet, borderColor: strong },
			moveHandleStyle: { color: strong },
			textStyle: { color: soft, fontSize: 12 },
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
