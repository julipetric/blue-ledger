<script>
	/**
	 * Alerts tab: one card per rule returned by /api/drift, in plan order.
	 *
	 * The state badge comes only from the engine's `state` field; the card body is chosen by
	 * the rule's `kind`:
	 *   max_pct    a share of the portfolio with a ceiling
	 *   pct_range  a share with a target range (informational drift, never an alert)
	 *   usd_band   a USD amount that should stay between a floor and a cap
	 */
	import { onMount } from 'svelte';
	import { getJson } from '$lib/api.js';
	import { usd, pct, bucketLabel } from '$lib/format.js';

	let driftRules = $state(null);
	let display = $state(null);
	let error = $state(null);
	let loading = $state(true);

	onMount(async () => {
		try {
			[driftRules, display] = await Promise.all([getJson('drift'), getJson('display')]);
		} catch (e) {
			error = e.message;
		} finally {
			loading = false;
		}
	});

	function badge(rule) {
		if (rule.suspended) return 'SUSPENDED';
		return { ok: 'OK', warn: 'LOW', alert: 'ALERT', soft: 'INFO' }[rule.state] ?? rule.state.toUpperCase();
	}

	function title(rule) {
		return bucketLabel(display, rule.bucket, rule.rule);
	}
</script>

<svelte:head>
	<title>Alerts - Blue Ledger</title>
</svelte:head>

<h2>Position alerts</h2>
<p class="subtitle">
	State of every rule in the plan. Caps and bands raise alerts when breached; target ranges are
	informational.
</p>

{#if loading}
	<p class="status">Loading alerts...</p>
{:else if error}
	<p class="status error">Error: {error}</p>
{:else if driftRules}
	<div class="rules-list">
		{#each driftRules as rule (rule.rule)}
			<div class="rule-row rule-{rule.state}">
				<div class="rule-header">
					<span class="rule-dot dot-{rule.state}"></span>
					<span class="rule-title">{title(rule)}</span>
					<span class="state-badge state-{rule.state}">{badge(rule)}</span>
				</div>

				{#if rule.kind === 'max_pct'}
					<div class="rule-body">
						<span class="metric">Actual: <strong>{pct(rule.actual_pct)}</strong></span>
						<span class="separator">/</span>
						<span class="threshold">Cap: <strong>{pct(rule.threshold_pct)}</strong></span>
						{#if rule.state === 'alert'}
							<span class="breach-note">Above the cap by {pct(rule.drift_pct)}</span>
						{/if}
					</div>
				{:else if rule.kind === 'pct_range'}
					<div class="rule-body">
						<span class="metric">Actual: <strong>{pct(rule.actual_pct)}</strong></span>
						<span class="separator">/</span>
						<span class="threshold">
							Target: <strong>{rule.target_low}-{rule.target_high}%</strong>
						</span>
						<span class="separator">/</span>
						<span class="metric drift-note-soft">
							Drift: <strong>{rule.drift_pct > 0 ? '+' : ''}{pct(rule.drift_pct)}</strong>
						</span>
					</div>
				{:else if rule.kind === 'usd_band'}
					<div class="rule-body">
						<span class="metric">Actual: <strong>{usd(rule.actual_usd, 'US$')}</strong></span>
						<span class="separator">/</span>
						{#if rule.suspended}
							<span class="threshold">No band while suspended</span>
						{:else}
							<span class="threshold">Floor: <strong>{usd(rule.floor_usd, 'US$')}</strong></span>
							<span class="separator">/</span>
							<span class="threshold">Cap: <strong>{usd(rule.cap_usd, 'US$')}</strong></span>
						{/if}
					</div>
					{#if !rule.suspended}
						<div class="threshold-visual">
							<div class="tier-bar">
								<span class="tier low-tier">LOW &lt; {usd(rule.floor_usd, 'US$')}</span>
								<span class="tier ok-tier">
									OK {usd(rule.floor_usd, 'US$')} - {usd(rule.cap_usd, 'US$')}
								</span>
								<span class="tier high-tier">ALERT &gt; {usd(rule.cap_usd, 'US$')}</span>
							</div>
						</div>
					{/if}
				{/if}
			</div>
		{/each}
	</div>
{/if}

<style>
	h2 {
		margin-bottom: 0.25rem;
		color: #1a1a2e;
	}

	.subtitle {
		color: #666;
		font-size: 0.85rem;
		margin-bottom: 1.5rem;
	}

	.status {
		color: #666;
		font-style: italic;
	}

	.status.error {
		color: #c0392b;
		font-style: normal;
	}

	.rules-list {
		display: flex;
		flex-direction: column;
		gap: 1rem;
	}

	.rule-row {
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		overflow: hidden;
	}

	.rule-alert {
		border-color: #e74c3c;
	}

	.rule-warn {
		border-color: #e67e22;
	}

	.rule-ok {
		border-color: #27ae60;
	}

	.rule-soft {
		border-color: #2980b9;
	}

	.rule-header {
		display: flex;
		align-items: center;
		gap: 0.75rem;
		padding: 0.75rem 1rem;
		background: #f8f8f8;
		border-bottom: 1px solid #e0e0e0;
	}

	.rule-alert .rule-header {
		background: #fadbd8;
		border-color: #e74c3c;
	}

	.rule-warn .rule-header {
		background: #fdebd0;
		border-color: #e67e22;
	}

	.rule-ok .rule-header {
		background: #d4efdf;
		border-color: #27ae60;
	}

	.rule-soft .rule-header {
		background: #d6eaf8;
		border-color: #2980b9;
	}

	.rule-dot {
		width: 0.75rem;
		height: 0.75rem;
		border-radius: 50%;
		flex-shrink: 0;
	}

	.dot-ok { background: #27ae60; }
	.dot-warn { background: #e67e22; }
	.dot-alert { background: #e74c3c; }
	.dot-soft { background: #2980b9; }

	.rule-title {
		flex: 1;
		font-weight: 600;
		color: #1a1a2e;
		font-size: 0.95rem;
	}

	.state-badge {
		display: inline-block;
		padding: 0.2rem 0.6rem;
		border-radius: 4px;
		font-weight: 700;
		font-size: 0.75rem;
		text-transform: uppercase;
		letter-spacing: 0.05em;
	}

	.state-ok {
		background: #27ae60;
		color: #fff;
	}

	.state-warn {
		background: #e67e22;
		color: #fff;
	}

	.state-alert {
		background: #e74c3c;
		color: #fff;
	}

	.state-soft {
		background: #2980b9;
		color: #fff;
	}

	.rule-body {
		display: flex;
		align-items: center;
		gap: 0.75rem;
		flex-wrap: wrap;
		padding: 0.75rem 1rem;
	}

	.metric, .threshold {
		font-size: 0.9rem;
		color: #333;
	}

	.separator {
		color: #aaa;
	}

	.breach-note {
		font-size: 0.85rem;
		color: #c0392b;
		font-weight: 600;
	}

	.drift-note-soft {
		color: #1a5276;
	}

	.threshold-visual {
		padding: 0 1rem 0.75rem;
	}

	.tier-bar {
		display: flex;
		border-radius: 4px;
		overflow: hidden;
		font-size: 0.72rem;
		font-weight: 600;
	}

	.tier {
		padding: 0.3rem 0.6rem;
		white-space: nowrap;
	}

	.low-tier {
		background: #fdebd0;
		color: #d35400;
		flex: 1;
	}

	.ok-tier {
		background: #d4efdf;
		color: #1e8449;
		flex: 2;
	}

	.high-tier {
		background: #fadbd8;
		color: #c0392b;
		flex: 1;
	}

</style>
