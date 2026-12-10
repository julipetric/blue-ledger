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
	<Status state="error" message={error} />
{:else if !d}
	<Status state="loading" lines={6} />
{:else}
	<div class="page-head">
		<h1>{t('alerts.heading')}</h1>
		{#if d.drift.length > 0}
			<p>{t('alerts.intro', { count: d.drift.length, summary })}</p>
		{/if}
	</div>

	{#if d.drift.length === 0}
		<div class="section">
			<Status state="empty" message={t('alerts.empty')} />
		</div>
	{:else}
		<ol class="rules">
			{#each d.drift as r (r.rule)}
				{@const s = ruleState(r)}
				<li class="rule {s.key}">
					<div class="head">
						<h2>{bucketLabel(d.display, r.bucket, r.rule)}</h2>
						<span class="tag {s.key}">{tm(s.word)}</span>
					</div>
					<p class="sentence">{sentence(r)}</p>
					{#if guidance(r)}
						<p class="muted small">{guidance(r)}</p>
					{/if}
					{#if !r.suspended}
						<div class="scale-wrap"><RuleScale rule={r} {lens} /></div>
					{/if}
				</li>
			{/each}
		</ol>
	{/if}
{/if}

<style>
	.rules {
		display: grid;
		gap: 0;
		margin: var(--space-6) 0 0;
		padding: 0;
		list-style: none;
		max-width: 48rem;
	}

	.rule {
		display: grid;
		gap: var(--space-2);
		padding: var(--space-5) 0 var(--space-5) var(--space-5);
		border-top: var(--rule-width) solid var(--rule);
		border-left: 3px solid var(--rule-strong);
	}

	.rule:last-child {
		border-bottom: var(--rule-width) solid var(--rule);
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

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--space-2) var(--space-3);
	}

	.sentence {
		font-size: var(--step-0);
	}

	.scale-wrap {
		max-width: 34rem;
		margin-top: var(--space-1);
	}
</style>
