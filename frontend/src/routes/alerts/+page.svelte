<script>
	// Alerts: every rule of the plan, in plan order, with its state in words and on a scale.
	// The state comes only from the engine's `state` field; the sentence and the scale are
	// chosen by the rule's `kind`:
	//   max_pct    a share of the portfolio with a cap
	//   pct_range  a share with a target range; drift from it is informational, never an alert
	//   amount_band  an amount in the planning lens that should stay between a floor and a cap
	import { onMount } from 'svelte';
	import { t, tm } from '$lib/i18n.svelte.js';
	import { getAll } from '$lib/api.js';
	import { money, pct, bucketLabel, ruleState, planningLens } from '$lib/format.js';
	import RuleScale from '$lib/components/RuleScale.svelte';
	import Status from '$lib/components/Status.svelte';
	import AlertsArt from '$lib/components/art/AlertsArt.svelte';

	let d = $state(null);
	let error = $state(null);

	onMount(async () => {
		try {
			d = await getAll(['drift', 'display']);
		} catch (e) {
			error = e.message;
		}
	});

	let lens = $derived(d ? planningLens(d.display) : null);

	let counts = $derived.by(() => {
		const c = { alert: 0, warn: 0, soft: 0, ok: 0, suspended: 0 };
		for (const r of d?.drift ?? []) c[ruleState(r).key] = (c[ruleState(r).key] ?? 0) + 1;
		return c;
	});

	let summary = $derived.by(() => {
		const parts = [];
		for (const k of ['alert', 'warn', 'soft', 'ok', 'suspended']) {
			if (counts[k]) parts.push(t(`alerts.summary.${k}`, { count: counts[k] }));
		}
		return parts.join(', ') + '.';
	});

	function sentence(r) {
		const pts = (v) => t('alerts.points', { value: Math.abs(v).toFixed(1) });
		if (r.kind === 'max_pct') {
			const p = { actual: pct(r.actual_pct), cap: pct(r.threshold_pct, 0) };
			return r.actual_pct > r.threshold_pct
				? t('alerts.maxPct.over', { ...p, points: pts(r.drift_pct) })
				: t('alerts.maxPct.under', { ...p, points: pts(r.threshold_pct - r.actual_pct) });
		}
		if (r.kind === 'pct_range') {
			const p = { actual: pct(r.actual_pct), range: `${r.target_low}–${r.target_high}%` };
			if (r.drift_pct > 0) return t('alerts.range.above', { ...p, points: pts(r.drift_pct) });
			if (r.drift_pct < 0) return t('alerts.range.below', { ...p, points: pts(r.drift_pct) });
			return t('alerts.range.inside', p);
		}
		const fmt = (v) => money(v, lens);
		if (r.suspended) return t('alerts.band.suspended', { actual: fmt(r.actual) });
		const band = t('alerts.band.range', { floor: fmt(r.floor), cap: fmt(r.cap) });
		if (r.state === 'warn') return t('alerts.band.short', { actual: fmt(r.actual), amount: fmt(r.floor - r.actual), band });
		if (r.state === 'alert') return t('alerts.band.over', { actual: fmt(r.actual), amount: fmt(r.actual - r.cap), band });
		return t('alerts.band.inside', { actual: fmt(r.actual), band });
	}

	function guidance(r) {
		if (r.kind === 'pct_range') return t('alerts.guidance.range');
		if (r.kind === 'max_pct' && r.state === 'alert') return t('alerts.guidance.cap');
		if (r.kind === 'amount_band' && r.state === 'warn') return t('alerts.guidance.floor');
		if (r.kind === 'amount_band' && r.state === 'alert') return t('alerts.guidance.excess');
		return '';
	}
</script>

<svelte:head>
	<title>{t('alerts.title')} | Blue Ledger</title>
</svelte:head>

{#if error}
	<div class="panel"><Status state="error" message={error} /></div>
{:else if !d}
	<div class="panel"><Status state="loading" lines={6} /></div>
{:else}
	<div class="page-head">
		<h1>{t('alerts.heading')}</h1>
		{#if d.drift.length > 0}
			<p>{t('alerts.intro', { count: d.drift.length, summary })}</p>
		{/if}
	</div>

	{#if d.drift.length === 0}
		<section class="panel empty" aria-labelledby="clear-h">
			<AlertsArt />
			<h2 id="clear-h">{t('alerts.clear')}</h2>
			<p>{t('alerts.empty')}</p>
		</section>
	{:else}
		{#if counts.alert === 0 && counts.warn === 0}
			<p class="notice ok clear" role="status">{t('alerts.clear')}</p>
		{/if}
		<ol class="rules">
			{#each d.drift as r (r.rule)}
				{@const s = ruleState(r)}
				<li class="panel rule {s.key}">
					<div class="text">
						<div class="head">
							<h2>{bucketLabel(d.display, r.bucket, r.rule)}</h2>
							<span class="tag {s.key}">{tm(s.word)}</span>
						</div>
						<p class="sentence">{sentence(r)}</p>
						{#if guidance(r)}
							<p class="todo">{guidance(r)}</p>
						{/if}
					</div>
					{#if !r.suspended}
						<div class="scale-wrap"><RuleScale rule={r} {lens} /></div>
					{/if}
				</li>
			{/each}
		</ol>
	{/if}
{/if}

<style>
	.clear {
		margin-bottom: var(--space-5);
	}

	.rules {
		display: grid;
		gap: var(--space-4);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	/* A rule is one panel row: the rule, its state and what to do on the left, its scale on the
	   right; the scale drops below on narrow screens. A coloured edge repeats the state. */
	.rule {
		display: grid;
		gap: var(--space-4) var(--space-6);
		margin-top: 0;
		border-left: 4px solid var(--rule);
	}

	@media (min-width: 52rem) {
		.rule {
			grid-template-columns: minmax(0, 1fr) minmax(15rem, 24rem);
			align-items: center;
		}
	}

	.rule.alert {
		border-left-color: var(--red);
	}

	.rule.warn,
	.rule.soft {
		border-left-color: var(--amber);
	}

	.rule.ok {
		border-left-color: var(--green);
	}

	.text {
		display: grid;
		gap: var(--space-2);
		min-width: 0;
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2) var(--space-3);
	}

	.sentence {
		font-size: var(--step-0);
	}

	/* What to do about the state. */
	.todo {
		justify-self: start;
		padding: var(--space-2) var(--space-3);
		border-radius: var(--radius-control);
		background: var(--band);
		color: var(--ink);
		font-size: var(--step--1);
	}

	.scale-wrap {
		min-width: 0;
	}

	.empty {
		display: grid;
		justify-items: center;
		text-align: center;
	}

	.empty :global(svg) {
		max-width: 100%;
		height: auto;
		margin-bottom: var(--space-3);
	}

	.empty h2 + p {
		margin-top: var(--space-2);
	}
</style>
