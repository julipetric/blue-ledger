<script>
	/**
	 * Goals tab: milestone checklist, per-bucket target tracker, ladder tier progress and
	 * milestone ETAs.
	 *
	 * Every figure (gaps, ETAs, progress, arrows, phase labels) is computed by the API and
	 * only rendered here. Tiers, milestones and targets are iterated as the API returns them,
	 * so the view carries no plan-specific names; free text comes from each tier's `note`,
	 * each target's `note` and `display.notes`.
	 *
	 * Data sources:
	 *   /api/ladder      {tier_id: {name, kind, current_usd, target_usd, gap_usd, pct_filled, suspended, note}}
	 *   /api/milestones  {milestone_id: {name, tiers, gap_usd, eta_months, savings_rate_usd_mo, is_estimate, done}}
	 *   /api/targets     [{bucket, display_name, current_pct, target_low, target_high, cap_pct, current_usd,
	 *                      arrow, arrow_color, phase_label, show_progress_bar, progress_toward_target, note}]
	 *   /api/buffer      {status, actual_usd, floor_usd, cap_usd, suspended, label}
	 *   /api/display     {notes: [...]}
	 */
	import { onMount } from 'svelte';
	import { getJson } from '$lib/api.js';
	import { usd as fmtUsd, noteLines } from '$lib/format.js';

	let bufferData = $state(null);
	let targetsData = $state(null);
	let ladderData = $state(null);
	let milestonesData = $state(null);
	let display = $state(null);
	let error = $state(null);
	let loading = $state(true);

	onMount(async () => {
		try {
			[bufferData, targetsData, ladderData, milestonesData, display] = await Promise.all([
				getJson('buffer'),
				getJson('targets'),
				getJson('ladder'),
				getJson('milestones'),
				getJson('display')
			]);
		} catch (e) {
			error = e.message;
		} finally {
			loading = false;
		}
	});

	const usd = (v) => fmtUsd(v, 'US$');

	// Fill colors for tier bars, assigned by position in the ladder.
	const TIER_COLORS = ['#2980b9', '#8e44ad', '#16a085', '#d35400', '#2c3e50', '#7f8c8d'];
	const MILESTONE_COLORS = ['#2980b9', '#8e44ad', '#16a085', '#d35400'];

	let tiers = $derived(Object.entries(ladderData ?? {}));
	let milestones = $derived(Object.entries(milestonesData ?? {}));
	let notes = $derived(noteLines(display?.notes));
	let hasGauge = $derived(
		bufferData != null && bufferData.floor_usd != null && bufferData.cap_usd != null
	);

	function arrowGlyph(arrow) {
		return { up: '↑', down: '↓', check: '✓' }[arrow] ?? '-';
	}
</script>

<svelte:head>
	<title>Goals - Blue Ledger</title>
</svelte:head>

<h2>Goals</h2>
<p class="subtitle">Plan milestones, bucket targets and ladder progress.</p>

{#if loading}
	<p class="status">Loading...</p>
{:else if error}
	<p class="status error">Error: {error}</p>
{:else}
	{#if milestones.length > 0}
		<section class="checklist-section">
			<h3>Milestones</h3>
			<ul class="checklist">
				{#each milestones as [id, m] (id)}
					<li class={m.done ? 'done' : 'pending'}>
						<span class="check">{m.done ? '✓' : '○'}</span>
						<div class="item-body">
							<span class="item-title">{m.name}</span>
							<span class="item-note">
								{#if m.done}
									Completed
								{:else}
									{usd(m.gap_usd)} to go
									{#if m.eta_months != null}
										· ~{m.eta_months} months (estimate)
									{/if}
								{/if}
							</span>
						</div>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	{#if targetsData && targetsData.length > 0}
		<section class="targets-section">
			<h3>Targets by bucket</h3>
			{#each targetsData as row (row.bucket)}
				<div class="target-row">
					<div class="target-main">
						<span class="target-name">{row.display_name}</span>
						<span class="target-value">
							{#if row.current_usd != null}
								{usd(row.current_usd)}
							{:else}
								{row.current_pct}%
							{/if}
						</span>
						{#if row.target_low != null && row.target_high != null}
							<span class="target-target">target {row.target_low}-{row.target_high}%</span>
						{:else if row.cap_pct != null}
							<span class="target-target">cap {row.cap_pct}%</span>
						{/if}
						{#if row.arrow !== 'none'}
							<span style="color: {row.arrow_color}; font-weight: 600;">{arrowGlyph(row.arrow)}</span>
						{/if}
						<span class="phase-label">{row.phase_label}</span>
					</div>
					{#if row.show_progress_bar}
						<div class="progress-bar-track" style="margin-top: 0.4rem;">
							<div
								class="progress-bar-fill"
								style="width: {row.progress_toward_target}%; background: #27ae60"
								role="progressbar"
								aria-valuenow={row.progress_toward_target}
								aria-valuemin="0"
								aria-valuemax="100"
							></div>
						</div>
					{/if}
					{#if row.note}
						<p class="target-note">{row.note}</p>
					{/if}
				</div>
			{/each}
		</section>
	{/if}

	{#if tiers.length > 0}
		<section class="tiers-section">
			<h3>Ladder progress</h3>

			{#each tiers as [id, t], i (id)}
				{@const pct = Math.min(100, t.pct_filled ?? 0)}
				<div class="tier-card">
					<div class="tier-header">
						<span class="tier-label">{t.name}</span>
					</div>
					<div class="tier-amounts">
						<span class="current">{usd(t.current_usd)}</span>
						{#if t.suspended}
							<span class="gap">(cap suspended)</span>
						{:else}
							<span class="sep">of</span>
							<span class="target">{usd(t.target_usd)}</span>
							{#if t.gap_usd > 0}
								<span class="gap">({usd(t.gap_usd)} to go)</span>
							{:else}
								<span class="gap complete">Complete</span>
							{/if}
						{/if}
					</div>
					{#if t.suspended}
						<!-- A suspended cap is not a goal: no bar or gauge. -->
					{:else if t.kind === 'cap' && hasGauge}
						{@const maxVal = bufferData.cap_usd * 1.25}
						{@const lowW = (bufferData.floor_usd / maxVal) * 100}
						{@const okW = ((bufferData.cap_usd - bufferData.floor_usd) / maxVal) * 100}
						{@const highW = 100 - lowW - okW}
						{@const cursorPct = Math.min(100, (bufferData.actual_usd / maxVal) * 100)}
						<div class="buffer-gauge">
							<div class="buffer-gauge-track" role="img" aria-label="Cushion status: {bufferData.status}">
								<div class="gauge-seg gauge-low" style="width:{lowW}%"></div>
								<div class="gauge-seg gauge-ok" style="width:{okW}%"></div>
								<div class="gauge-seg gauge-high" style="width:{highW}%"></div>
								<div class="gauge-cursor" style="left:{cursorPct}%"></div>
							</div>
							<div class="gauge-labels">
								<span class="gauge-lbl-zero">$0</span>
								<span class="gauge-lbl" style="left:{lowW}%">{usd(bufferData.floor_usd)}</span>
								<span class="gauge-lbl gauge-lbl-alert" style="left:{lowW + okW}%">{usd(bufferData.cap_usd)}</span>
							</div>
						</div>
					{:else}
						<div class="progress-bar-track">
							<div
								class="progress-bar-fill"
								style="width: {pct}%; background: {TIER_COLORS[i % TIER_COLORS.length]}"
								role="progressbar"
								aria-valuenow={pct}
								aria-valuemin="0"
								aria-valuemax="100"
							></div>
						</div>
						<div class="progress-pct">{t.pct_filled?.toFixed(1)}%</div>
					{/if}
					{#if t.note}
						<p class="tier-note">{t.note}</p>
					{/if}
				</div>
			{/each}
		</section>
	{/if}

	{#if milestones.length > 0}
		<section class="milestones-section">
			<h3>Milestone ETAs (estimates)</h3>
			<p class="estimate-warning">
				ETAs divide the remaining gap by the assumed monthly savings. They are estimates, not
				committed dates or financial projections.
			</p>

			<div class="milestones-row">
				{#each milestones as [id, m], i (id)}
					<div class="milestone-card" style="border-color: {MILESTONE_COLORS[i % MILESTONE_COLORS.length]}">
						<div class="milestone-title">{m.name}</div>
						<div class="milestone-body">
							<div class="milestone-metric">
								<span class="metric-label">Remaining</span>
								<span class="metric-value">{usd(m.gap_usd)}</span>
							</div>
							<div class="milestone-metric">
								<span class="metric-label">ETA</span>
								<span class="metric-value eta">
									{#if m.done}
										<span class="eta-complete">Completed</span>
									{:else if m.eta_months != null}
										~{m.eta_months} months <span class="estimate-tag">(estimate)</span>
									{:else}
										—
									{/if}
								</span>
							</div>
							<div class="milestone-rate">Assumed savings: {usd(m.savings_rate_usd_mo)}/month</div>
						</div>
						{#if m.is_estimate}
							<div class="estimate-badge">estimate</div>
						{/if}
					</div>
				{/each}
			</div>
		</section>
	{/if}

	{#if notes.length > 0}
		<section class="notes-section">
			<h3>Notes</h3>
			{#each notes as n}
				<p class="note">
					{#if n.title}<span class="note-title">{n.title}: </span>{/if}{n.text}
				</p>
			{/each}
		</section>
	{/if}
{/if}

<style>
	h2 {
		margin-bottom: 0.25rem;
		color: #1a1a2e;
	}

	h3 {
		margin: 0 0 1rem;
		font-size: 1rem;
		color: #2c3e50;
		font-weight: 600;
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

	/* Cushion gauge */
	.buffer-gauge {
		margin-top: 0.5rem;
	}

	.buffer-gauge-track {
		position: relative;
		height: 10px;
		border-radius: 5px;
		overflow: visible;
		display: flex;
	}

	.gauge-seg {
		height: 100%;
	}

	.gauge-seg:first-child {
		border-radius: 5px 0 0 5px;
	}

	.gauge-seg:last-of-type {
		border-radius: 0 5px 5px 0;
	}

	.gauge-low   { background: #f9e79f; }
	.gauge-ok    { background: #a9dfbf; }
	.gauge-high  { background: #f5b7b1; }

	.gauge-cursor {
		position: absolute;
		top: -3px;
		bottom: -3px;
		width: 3px;
		background: #1a1a2e;
		border-radius: 2px;
		transform: translateX(-50%);
		z-index: 1;
	}

	.gauge-labels {
		position: relative;
		height: 1.4rem;
		margin-top: 0.25rem;
		font-size: 0.7rem;
		color: #888;
	}

	.gauge-lbl-zero {
		position: absolute;
		left: 0;
	}

	.gauge-lbl {
		position: absolute;
		transform: translateX(-50%);
	}

	/* Checklist */
	.checklist-section {
		margin-bottom: 2rem;
	}

	.checklist {
		list-style: none;
		padding: 0;
		margin: 0;
		display: flex;
		flex-direction: column;
		gap: 0.5rem;
	}

	.checklist li {
		display: flex;
		align-items: flex-start;
		gap: 0.75rem;
		padding: 0.65rem 0.9rem;
		border-radius: 7px;
		border: 1px solid #e8e8e8;
	}

	.checklist li.done {
		background: #f4fdf7;
		border-color: #b7e4c7;
	}

	.checklist li.pending {
		background: #fafafa;
		border-color: #e8e8e8;
	}

	.check {
		font-size: 1rem;
		width: 1.2rem;
		text-align: center;
		flex-shrink: 0;
		margin-top: 0.05rem;
	}

	.done .check {
		color: #27ae60;
		font-weight: 700;
	}

	.pending .check {
		color: #bbb;
	}

	.item-body {
		display: flex;
		flex-direction: column;
		gap: 0.15rem;
	}

	.item-title {
		font-size: 0.9rem;
		font-weight: 600;
		color: #1a1a2e;
	}

	.done .item-title {
		color: #2d6a4f;
	}

	.item-note {
		font-size: 0.78rem;
		color: #888;
	}

	/* Targets tracker */
	.targets-section {
		margin-bottom: 2rem;
	}

	.target-row {
		padding: 0.65rem 0.9rem;
		border-radius: 7px;
		border: 1px solid #e8e8e8;
		background: #fafafa;
		margin-bottom: 0.5rem;
	}

	.target-main {
		display: flex;
		align-items: center;
		gap: 0.65rem;
		flex-wrap: wrap;
	}

	.target-name {
		font-size: 0.9rem;
		font-weight: 600;
		color: #1a1a2e;
		min-width: 160px;
	}

	.target-value {
		font-size: 0.9rem;
		color: #1a1a2e;
		font-weight: 600;
	}

	.target-target {
		font-size: 0.78rem;
		color: #888;
	}

	.phase-label {
		font-size: 0.78rem;
		color: #555;
		background: #f0f0f0;
		border-radius: 4px;
		padding: 0.1rem 0.5rem;
		margin-left: auto;
	}

	/* Tier progress cards */
	.tiers-section {
		margin-bottom: 2rem;
	}

	.tier-card {
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 1rem;
		margin-bottom: 0.75rem;
	}

	.tier-header {
		display: flex;
		align-items: baseline;
		gap: 0.75rem;
		margin-bottom: 0.5rem;
	}

	.tier-label {
		font-weight: 600;
		color: #1a1a2e;
		font-size: 0.95rem;
	}

	.tier-desc {
		font-size: 0.78rem;
		color: #888;
	}

	.tier-amounts {
		display: flex;
		align-items: baseline;
		gap: 0.5rem;
		margin-bottom: 0.5rem;
		font-size: 0.9rem;
	}

	.current {
		font-weight: 700;
		color: #1a1a2e;
		font-size: 1.05rem;
	}

	.sep {
		color: #aaa;
	}

	.target {
		color: #555;
	}

	.gap {
		font-size: 0.82rem;
		color: #888;
	}

	.gap.complete {
		color: #27ae60;
		font-weight: 600;
	}

	.progress-bar-track {
		height: 10px;
		background: #f0f0f0;
		border-radius: 5px;
		overflow: hidden;
		margin-bottom: 0.25rem;
	}

	.progress-bar-fill {
		height: 100%;
		border-radius: 5px;
		transition: width 0.3s ease;
	}

	.progress-pct {
		font-size: 0.78rem;
		color: #888;
		text-align: right;
	}

	/* Milestone ETA cards */
	.milestones-section {
		margin-top: 1.5rem;
	}

	.estimate-warning {
		font-size: 0.8rem;
		color: #888;
		margin-bottom: 1rem;
		padding: 0.5rem 0.75rem;
		background: #fffbea;
		border: 1px solid #f0e060;
		border-radius: 6px;
	}

	.milestones-row {
		display: flex;
		gap: 1.5rem;
		flex-wrap: wrap;
	}

	.milestone-card {
		flex: 1 1 240px;
		border: 1px solid #e0e0e0;
		border-radius: 8px;
		padding: 1rem;
		min-width: 240px;
		position: relative;
	}


	.milestone-title {
		font-weight: 700;
		color: #1a1a2e;
		font-size: 0.95rem;
		margin-bottom: 0.75rem;
	}

	.milestone-body {
		display: flex;
		flex-direction: column;
		gap: 0.4rem;
	}

	.milestone-metric {
		display: flex;
		justify-content: space-between;
		align-items: baseline;
	}

	.metric-label {
		font-size: 0.82rem;
		color: #666;
	}

	.metric-value {
		font-weight: 600;
		color: #1a1a2e;
		font-size: 0.95rem;
	}

	.metric-value.eta {
		color: #2c3e50;
	}

	.estimate-tag {
		font-size: 0.78rem;
		color: #888;
		font-weight: normal;
	}

	.eta-complete {
		color: #27ae60;
		font-weight: 700;
	}

	.milestone-rate {
		font-size: 0.78rem;
		color: #aaa;
		margin-top: 0.5rem;
		border-top: 1px solid #f0f0f0;
		padding-top: 0.4rem;
	}

	.estimate-badge {
		display: inline-block;
		margin-top: 0.75rem;
		padding: 0.15rem 0.5rem;
		background: #fef9e7;
		border: 1px solid #f0c040;
		border-radius: 4px;
		font-size: 0.72rem;
		color: #856404;
		font-style: italic;
	}

	.notes-section {
		margin-top: 2rem;
	}

	.note {
		font-size: 0.85rem;
		color: #555;
		margin: 0 0 0.5rem;
	}

	.note-title {
		font-weight: 600;
		color: #1a1a2e;
	}

	.tier-note {
		font-size: 0.78rem;
		color: #888;
		margin: 0.4rem 0 0;
	}

	.target-note {
		font-size: 0.78rem;
		color: #888;
		margin: 0.3rem 0 0;
	}
</style>
