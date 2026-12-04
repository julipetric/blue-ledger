<script>
	// Alerts: every rule of the plan, in plan order, with its state in words and on a scale.
	// The state comes only from the engine's `state` field; the sentence and the scale are
	// chosen by the rule's `kind`:
	//   max_pct    a share of the portfolio with a cap
	//   pct_range  a share with a target range; drift from it is informational, never an alert
	//   amount_band  an amount in the planning lens that should stay between a floor and a cap
	import { onMount } from 'svelte';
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
		const n = (k, one, many) => counts[k] && parts.push(`${counts[k]} ${counts[k] === 1 ? one : many}`);
		n('alert', 'rule over its cap', 'rules over their caps');
		n('warn', 'below its floor', 'below their floors');
		n('soft', 'off its target range', 'off their target ranges');
		n('ok', 'within limits', 'within limits');
		n('suspended', 'suspended', 'suspended');
		return parts.join(', ') + '.';
	});

	function sentence(r) {
		const pts = (v) => `${Math.abs(v).toFixed(1)} points`;
		if (r.kind === 'max_pct') {
			return r.actual_pct > r.threshold_pct
				? `${pct(r.actual_pct)} of the portfolio, ${pts(r.drift_pct)} over its ${pct(r.threshold_pct, 0)} cap.`
				: `${pct(r.actual_pct)} of the portfolio, ${pts(r.threshold_pct - r.actual_pct)} under its ${pct(r.threshold_pct, 0)} cap.`;
		}
		if (r.kind === 'pct_range') {
			const range = `${r.target_low}–${r.target_high}%`;
			if (r.drift_pct > 0) return `${pct(r.actual_pct)} of the portfolio, ${pts(r.drift_pct)} above its ${range} target.`;
			if (r.drift_pct < 0) return `${pct(r.actual_pct)} of the portfolio, ${pts(r.drift_pct)} below its ${range} target.`;
			return `${pct(r.actual_pct)} of the portfolio, inside its ${range} target.`;
		}
		const fmt = (v) => money(v, lens);
		if (r.suspended) return `${fmt(r.actual)} held. The band does not apply while the rule is suspended.`;
		const band = `${fmt(r.floor)} to ${fmt(r.cap)}`;
		if (r.state === 'warn') return `${fmt(r.actual)} held, ${fmt(r.floor - r.actual)} short of the ${band} band.`;
		if (r.state === 'alert') return `${fmt(r.actual)} held, ${fmt(r.actual - r.cap)} over the ${band} band.`;
		return `${fmt(r.actual)} held, inside the ${band} band.`;
	}

	function guidance(r) {
		if (r.kind === 'pct_range') return 'Target ranges steer new contributions; they never raise an alert.';
		if (r.kind === 'max_pct' && r.state === 'alert') return 'Above a cap, new money goes elsewhere until the share falls back.';
		if (r.kind === 'amount_band' && r.state === 'warn') return 'Refill the bucket up to the floor.';
		if (r.kind === 'amount_band' && r.state === 'alert') return 'Move the excess over the cap to another bucket.';
		return '';
	}
</script>

<svelte:head>
	<title>Alerts | Blue Ledger</title>
</svelte:head>

{#if error}
	<Status state="error" message={error} />
{:else if !d}
	<Status state="loading" lines={6} />
{:else}
	<div class="page-head">
		<h1>Alerts</h1>
		{#if d.drift.length > 0}
			<p>{d.drift.length} {d.drift.length === 1 ? 'rule' : 'rules'} in the plan: {summary}</p>
		{/if}
	</div>

	{#if d.drift.length === 0}
		<div class="section">
			<Status state="empty" message="The plan has no rules. Add caps, target ranges or amount bands under `rules` in plan.yaml." />
		</div>
	{:else}
		<ol class="rules">
			{#each d.drift as r (r.rule)}
				{@const s = ruleState(r)}
				<li class="rule {s.key}">
					<div class="head">
						<h2>{bucketLabel(d.display, r.bucket, r.rule)}</h2>
						<span class="tag {s.key}">{s.word}</span>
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
