<script>
	// Dashboard: the portfolio in each configured lens, the running result since the first
	// contribution, the portfolio against the configured benchmark, and what the plan flags.
	// The benchmark series is what the same contributions would be worth had they followed
	// the benchmark (display.benchmark) from each contribution date; values are in the
	// planning lens.
	import { onMount } from 'svelte';
	import { getAll } from '$lib/api.js';
	import { token, seriesColors } from '$lib/charts.js';
	import { theme } from '$lib/theme.svelte.js';
	import { auth, isSignedIn } from '$lib/auth.svelte.js';
	import { account } from '$lib/account.svelte.js';
	import { t, tm } from '$lib/i18n.svelte.js';
	import { money, signedMoney, signedPct, pct, longDate, compact, bucketLabel, ruleState, planningLens } from '$lib/format.js';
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
	let askAssistant = $derived(auth.assistant && isSignedIn() && !auth.needsCode && !!account.book);
	const QUESTIONS = ['spotlight.home.q1', 'spotlight.home.q2'];
	let benchLabel = $derived(d?.display.benchmark?.label ?? t('home.bench.default'));

	let chartOptions = $derived(d && d.benchmark.length > 0 ? benchmarkOptions(d.benchmark, theme.current, lens, benchLabel) : null);

	function benchmarkOptions(rows, _theme, lens, benchLabel) {
		const accent = token('accent');
		// The benchmark takes the second series colour: the sun mark, which reaches 3:1 on the sheet.
		const benchmark = seriesColors()[1];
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
					name: t('home.chart.portfolio'),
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
					lineStyle: { color: benchmark, width: 1.5, type: 'dashed' },
					itemStyle: { color: benchmark }
				}
			]
		};
	}
</script>

<svelte:head>
	<title>{t('home.title')}</title>
</svelte:head>

{#if error}
	<div class="panel"><Status state="error" message={error} /></div>
{:else if !d}
	<div class="panel"><Status state="loading" lines={6} /></div>
{:else}
	<div class="page-head">
		<h1>{t('home.head.title', { date: longDate(summary.valuation_date) })}</h1>
		<p>{t('home.head.lead', { lenses: d.display.lenses.map((l) => l.label).join(', ') })}</p>
	</div>

	<LensBoard totals={d.snapshot.lens_totals} lenses={d.display.lenses} gainPct={summary.gain_pct} />

	<div class="row result-row">
		<section class="panel result" aria-labelledby="result-h">
			<h2 id="result-h">{t('home.result.title')}</h2>
			<div class="gain">
				<span class="gain-label">{t('home.result.gain')}</span>
				<span class="gain-figure" class:pos={summary.gain >= 0} class:neg={summary.gain < 0}>
					{signedMoney(summary.gain, lens)}
				</span>
				<span class="gain-pct" class:pos={summary.gain >= 0} class:neg={summary.gain < 0}>
					{signedPct(summary.gain_pct)}
				</span>
			</div>
			<dl class="support">
				<div>
					<dt>{t('home.result.invested')}</dt>
					<dd>{money(summary.invested, lens)}</dd>
				</div>
				<div>
					<dt>{t('home.result.current')}</dt>
					<dd>{money(summary.current, lens)}</dd>
				</div>
				{#if lastBench}
					<div>
						<dt>{t('home.result.versus', { benchmark: benchLabel })}</dt>
						<dd class:pos={lastBench.gap >= 0} class:neg={lastBench.gap < 0}>
							{signedMoney(lastBench.gap, lens)}
						</dd>
					</div>
				{/if}
			</dl>
			<p class="muted small">{t('home.result.amountsIn', { lens: lens.label })}</p>
		</section>

		<section class="panel" aria-labelledby="bench-h">
			<div class="panel-head">
				<div>
					<h2 id="bench-h">{t('home.bench.title', { benchmark: benchLabel })}</h2>
					<p>{t('home.bench.lead', { benchmark: benchLabel })}</p>
				</div>
			</div>
			{#if chartOptions}
				<ChartBox
					options={chartOptions}
					height={340}
					label={t('home.bench.label', { benchmark: benchLabel, lens: lens.label })}
				/>
			{:else}
				<Status state="empty" message={t('home.bench.empty')} />
			{/if}
		</section>
	</div>

	<div class="row pair">
		<section class="panel stack" aria-labelledby="flag-h">
			<h2 id="flag-h">{t('home.flags.title')}</h2>
			{#if flagged.length === 0}
				<p class="muted">{t('home.flags.none')}</p>
			{:else}
				<ul class="flags">
					{#each flagged as rule (rule.rule)}
						{@const s = ruleState(rule)}
						<li>
							<span>{bucketLabel(d.display, rule.bucket, rule.rule)}</span>
							<span class="tag {s.key}">{tm(s.word)}</span>
						</li>
					{/each}
				</ul>
			{/if}
			<a class="more" href="/alerts">{t('home.flags.review')}</a>
		</section>

		<section class="panel stack" aria-labelledby="next-h">
			<h2 id="next-h">{t('home.goal.title')}</h2>
			{#if nextGoal}
				<p class="goal-name">{nextGoal.name}</p>
				<div class="goal-progress">
					<div class="track" aria-hidden="true"><div class="fill" style="width: {Math.min(100, nextGoal.pct_filled)}%"></div></div>
					<span class="small">{pct(nextGoal.pct_filled)}</span>
				</div>
				<p class="muted">
					{#if nextGoal.eta_months != null}
						{t('home.goal.gapEta', {
							count: Math.round(nextGoal.eta_months),
							gap: money(nextGoal.gap, lens),
							months: Math.round(nextGoal.eta_months),
							savings: money(goals.savings_per_month, lens)
						})}
					{:else}
						{t('home.goal.gap', { gap: money(nextGoal.gap, lens) })}
					{/if}
				</p>
			{:else if goals?.goals.length}
				<p class="muted">{t('home.goal.allDone')}</p>
			{:else}
				<p class="muted">{t('home.goal.none')}</p>
			{/if}
			<a class="more" href="/goals">{t('home.goal.see')}</a>
		</section>
	</div>

	{#if askAssistant}
		<aside class="panel ask" aria-labelledby="ask-h">
			<div>
				<h2 id="ask-h">{t('spotlight.home.title')}</h2>
				<p class="muted">{t('spotlight.home.lead')}</p>
			</div>
			<ul>
				{#each QUESTIONS as q}
					<li><a class="btn" href={`/assistant?q=${encodeURIComponent(t(q))}`}>{t(q)}</a></li>
				{/each}
			</ul>
		</aside>
	{/if}
{/if}

<style>
	/* A row of panels under the board: they stack on narrow screens and split the column on wide
	   ones. */
	.row {
		display: grid;
		gap: var(--space-5);
		margin-top: var(--space-5);
	}

	.row > .panel {
		margin-top: 0;
	}

	@media (min-width: 48rem) {
		.pair {
			grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
		}
	}

	@media (min-width: 64rem) {
		.result-row {
			grid-template-columns: minmax(0, 5fr) minmax(0, 8fr);
			align-items: stretch;
		}
	}

	.result {
		display: flex;
		flex-direction: column;
		gap: var(--space-4);
	}

	/* The gain is the figure of the panel; everything else supports it. */
	.gain {
		display: grid;
		gap: var(--space-1);
	}

	.gain-label {
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
	}

	.gain-figure {
		font-size: var(--step-4);
		font-weight: 650;
		line-height: 1.1;
		letter-spacing: -0.02em;
		overflow-wrap: anywhere;
	}

	.gain-pct {
		font-size: var(--step-1);
		font-weight: 600;
	}

	.support {
		display: grid;
		gap: 0;
		margin: 0;
		border-top: var(--rule-width) solid var(--rule);
	}

	.support > div {
		display: flex;
		align-items: baseline;
		justify-content: space-between;
		gap: var(--space-3);
		padding: var(--space-3) 0;
		border-bottom: var(--rule-width) solid var(--rule);
	}

	.support dt {
		color: var(--ink-soft);
	}

	.support dd {
		margin: 0;
		font-weight: 600;
	}

	.result .small {
		margin-top: auto;
	}

	.stack {
		display: flex;
		flex-direction: column;
		align-items: flex-start;
		gap: var(--space-3);
	}

	.stack > h2:first-child {
		margin-bottom: 0;
	}

	.more {
		margin-top: auto;
		padding-top: var(--space-2);
		font-weight: 600;
	}

	.flags {
		display: grid;
		align-self: stretch;
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.flags li {
		display: flex;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-3);
		padding: var(--space-2) 0;
		border-bottom: var(--rule-width) solid var(--rule);
	}

	.goal-name {
		color: var(--ink);
		font-family: var(--font-display);
		font-size: var(--step-2);
		font-weight: 650;
		letter-spacing: -0.02em;
		line-height: 1.2;
	}

	.goal-progress {
		display: flex;
		align-items: center;
		align-self: stretch;
		gap: var(--space-3);
	}

	.goal-progress .track {
		flex: 1;
		height: 0.625rem;
	}

	.ask {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-4);
		margin-top: var(--space-5);
	}

	.ask ul {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2);
		margin: 0;
		padding: 0;
		list-style: none;
	}
</style>
