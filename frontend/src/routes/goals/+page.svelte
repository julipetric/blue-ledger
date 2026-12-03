<script>
	// Goals: the plan's milestones in order, the ladder tiers they are made of, and the
	// direction of every bucket. Gaps, ETAs, progress and phases are computed by the API and
	// only rendered here; tiers, milestones and targets are iterated as the API returns them,
	// so the view carries no plan-specific names.
	//
	//   /api/milestones  {id: {name, tiers, gap_usd, eta_months, savings_rate_usd_mo, is_estimate, done}}
	//   /api/ladder      {id: {name, kind, current_usd, target_usd, gap_usd, pct_filled, suspended, note}}
	//   /api/buffer      {status, actual_usd, floor_usd, cap_usd, suspended, bucket, label}
	//   /api/targets     [{bucket, display_name, current_pct, current_usd, target_low, target_high,
	//                      cap_pct, arrow, phase, phase_label, show_progress_bar,
	//                      progress_toward_target, note}]
	import { onMount } from 'svelte';
	import { getAll } from '$lib/api.js';
	import { usd, pct, noteLines, humanize } from '$lib/format.js';
	import RuleScale from '$lib/components/RuleScale.svelte';
	import Status from '$lib/components/Status.svelte';

	let d = $state(null);
	let error = $state(null);

	onMount(async () => {
		try {
			d = await getAll(['milestones', 'ladder', 'buffer', 'targets', 'display']);
		} catch (e) {
			error = e.message;
		}
	});

	let milestones = $derived(Object.entries(d?.milestones ?? {}));
	let tiers = $derived(Object.entries(d?.ladder ?? {}));
	let notes = $derived(noteLines(d?.display.notes));
	let savingsRate = $derived(milestones.find(([, m]) => m.savings_rate_usd_mo)?.[1].savings_rate_usd_mo);

	// Share of a milestone already funded: its tiers' targets against the remaining gap.
	function funded(m) {
		const target = m.tiers.reduce((s, id) => s + (d.ladder[id]?.target_usd ?? 0), 0);
		return target > 0 ? Math.max(0, Math.min(100, (1 - m.gap_usd / target) * 100)) : 100;
	}

	// The cushion tier is a band, drawn like its rule on the Alerts page.
	let bufferRule = $derived(
		d?.buffer && d.buffer.floor_usd != null && d.buffer.cap_usd != null
			? {
					kind: 'usd_band',
					actual_usd: d.buffer.actual_usd,
					floor_usd: d.buffer.floor_usd,
					cap_usd: d.buffer.cap_usd,
					suspended: d.buffer.suspended,
					state: { SHORT: 'warn', OK: 'ok', ALERT: 'alert' }[d.buffer.status] ?? 'ok'
				}
			: null
	);

	const PHASES = { grow: 'Grow', reduce: 'Reduce', monitor: 'Watch the cap', operational: 'Operational' };
	const ARROWS = { up: '↑', down: '↓', check: '✓' };

	// phase_label is "<phase>" or "<phase> · <condition>"; the condition reads as a clause.
	function phaseText(row) {
		const [, ...rest] = row.phase_label.split(' · ');
		const phase = PHASES[row.phase] ?? humanize(row.phase);
		// A monitored bucket's condition repeats its cap, already shown in the Target column.
		if (row.phase === 'monitor' || rest.length === 0) return phase;
		return `${phase}, ${rest.join(', ')}`;
	}

	function targetText(row) {
		if (row.target_low != null && row.target_high != null) return `${row.target_low}–${row.target_high}%`;
		if (row.cap_pct != null) return `at most ${row.cap_pct}%`;
		return '—';
	}
</script>

<svelte:head>
	<title>Goals | Blue Ledger</title>
</svelte:head>

{#if error}
	<Status state="error" message={error} />
{:else if !d}
	<Status state="loading" lines={8} />
{:else}
	<div class="page-head">
		<h1>Goals</h1>
		<p>The plan's milestones in the order they are funded, the tiers behind them, and where each bucket is headed.</p>
	</div>

	<section class="section" aria-labelledby="ms-h">
		<h2 id="ms-h">Milestones</h2>
		{#if milestones.length === 0}
			<Status state="empty" message="The plan has no milestones. Add them under `milestones` in plan.yaml." />
		{:else}
			<ol class="milestones">
				{#each milestones as [id, m], i (id)}
					{@const f = funded(m)}
					<li class:done={m.done}>
						<span class="step" aria-hidden="true">{m.done ? '✓' : i + 1}</span>
						<div class="body">
							<div class="title">
								<h3>{m.name}</h3>
								{#if m.done}<span class="tag done">Done</span>{/if}
							</div>
							{#if !m.done}
								<p>
									<strong>{usd(m.gap_usd)}</strong> to go{#if m.eta_months != null}, about
										<strong>{Math.round(m.eta_months)} months</strong>{/if}.
								</p>
								<div class="track" role="progressbar" aria-label="{m.name} funded" aria-valuenow={Math.round(f)} aria-valuemin="0" aria-valuemax="100">
									<div class="fill" style="width: {f}%"></div>
								</div>
								<p class="muted small">{pct(f, 0)} funded across {m.tiers.map((t) => d.ladder[t]?.name ?? t).join(' and ')}.</p>
							{/if}
						</div>
					</li>
				{/each}
			</ol>
			{#if savingsRate}
				<p class="muted small estimate">
					Months are estimates: the remaining gap divided by savings of {usd(savingsRate)} a month.
					They are not committed dates.
				</p>
			{/if}
		{/if}
	</section>

	{#if tiers.length > 0}
		<section class="section" aria-labelledby="ladder-h">
			<h2 id="ladder-h">Ladder</h2>
			<p class="lead">Tiers of liquid money, funded from the top.</p>
			<div class="tiers">
				{#each tiers as [id, t] (id)}
					<article class="tier">
						<header>
							<h3>{t.name}</h3>
							<p class="amounts">
								<strong>{usd(t.current_usd)}</strong>
								{#if !t.suspended}
									<span class="muted">{t.kind === 'cap' ? 'cap' : 'of'} {usd(t.target_usd)}</span>
								{/if}
							</p>
						</header>
						{#if t.suspended}
							<p class="muted small">The cap is suspended, so this tier has no goal for now.</p>
						{:else if t.kind === 'cap' && bufferRule}
							<RuleScale rule={bufferRule} />
						{:else}
							{@const f = Math.min(100, t.pct_filled ?? 0)}
							<div class="track" role="progressbar" aria-label="{t.name} filled" aria-valuenow={Math.round(f)} aria-valuemin="0" aria-valuemax="100">
								<div class="fill" class:full={t.gap_usd <= 0} style="width: {f}%"></div>
							</div>
							<p class="small muted">
								{t.gap_usd > 0 ? `${usd(t.gap_usd)} to go, ${pct(t.pct_filled)} filled.` : 'Funded.'}
							</p>
						{/if}
						{#if t.note}<p class="note">{t.note}</p>{/if}
					</article>
				{/each}
			</div>
		</section>
	{/if}

	{#if d.targets.length > 0}
		<section class="section" aria-labelledby="tg-h">
			<h2 id="tg-h">Direction by bucket</h2>
			<p class="lead">Where new money goes. Arrows show the way each bucket should move.</p>
			<ul class="targets">
				<li class="cols" aria-hidden="true">
					<span>Bucket</span><span class="num">Now</span><span class="num">Target</span><span>Plan</span>
				</li>
				{#each d.targets as row (row.bucket)}
					<li>
						<div class="bucket">
							<span class="name">{row.display_name}</span>
							{#if row.note}<span class="row-note">{row.note}</span>{/if}
						</div>
						<div class="num">
							<span class="lbl">Now</span>
							{row.current_usd != null ? usd(row.current_usd) : pct(row.current_pct)}
							{#if row.show_progress_bar && row.progress_toward_target != null}
								<span class="row-note">{pct(row.progress_toward_target, 0)} of the way</span>
							{/if}
						</div>
						<div class="num"><span class="lbl">Target</span>{targetText(row)}</div>
						<div class="plan">
							<span class="lbl">Plan</span>
							{#if ARROWS[row.arrow]}<span class="arrow" aria-hidden="true">{ARROWS[row.arrow]}</span>{/if}
							{phaseText(row)}
						</div>
					</li>
				{/each}
			</ul>
		</section>
	{/if}

	{#if notes.length > 0}
		<section class="section notes" aria-labelledby="notes-h">
			<h2 id="notes-h">Notes from the plan</h2>
			{#each notes as n}
				<p>{#if n.title}<strong>{n.title}.</strong> {/if}{n.text}</p>
			{/each}
		</section>
	{/if}
{/if}

<style>
	.lead {
		margin: var(--space-1) 0 var(--space-4);
		color: var(--ink-soft);
	}

	/* Milestones are a sequence, so they carry step numbers on a ruled spine. */
	.milestones {
		margin: var(--space-4) 0 0;
		padding: 0;
		list-style: none;
		max-width: 44rem;
	}

	.milestones li {
		display: grid;
		grid-template-columns: 2rem 1fr;
		gap: var(--space-4);
		position: relative;
		padding-bottom: var(--space-5);
	}

	.milestones li:not(:last-child)::before {
		content: '';
		position: absolute;
		left: calc(1rem - 1px);
		top: 2rem;
		bottom: 0;
		border-left: 2px solid var(--rule-strong);
	}

	.step {
		display: grid;
		place-items: center;
		width: 2rem;
		height: 2rem;
		border-radius: 50%;
		border: 2px solid var(--accent);
		color: var(--accent);
		font-weight: 700;
		background: var(--paper);
	}

	.done .step {
		background: var(--green);
		border-color: var(--green);
		color: var(--sheet);
	}

	.body {
		display: grid;
		gap: var(--space-2);
		padding-top: 0.2rem;
	}

	.title {
		display: flex;
		align-items: baseline;
		gap: var(--space-3);
	}

	.title h3 {
		font-size: var(--step-1);
	}

	.estimate {
		margin-top: var(--space-2);
	}

	.tiers {
		display: grid;
		gap: var(--space-5);
	}

	@media (min-width: 60rem) {
		.tiers {
			grid-template-columns: repeat(3, 1fr);
		}
	}

	.tier {
		display: grid;
		gap: var(--space-3);
		align-content: start;
		padding-top: var(--space-3);
		border-top: 2px solid var(--ink);
	}

	.tier header {
		display: grid;
		gap: var(--space-1);
	}

	.amounts strong {
		font-size: var(--step-2);
		font-weight: 650;
	}

	.fill.full {
		background: var(--green);
	}

	.note {
		font-size: var(--step--1);
		color: var(--ink-soft);
	}

	/* One row per bucket: four columns on wide screens, stacked with labels on narrow ones. */
	.targets {
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.targets li {
		display: grid;
		grid-template-columns: minmax(0, 1fr) 7rem 7rem minmax(0, 1fr);
		gap: var(--space-1) var(--space-4);
		padding: var(--space-3) 0;
		border-bottom: var(--rule-width) solid var(--rule);
	}

	.targets .cols {
		padding-top: 0;
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
		border-bottom-color: var(--rule-strong);
	}

	.targets .num {
		text-align: right;
	}

	.lbl {
		display: none;
	}

	@media (max-width: 40rem) {
		.targets li {
			grid-template-columns: minmax(0, 1fr);
		}

		.targets .cols {
			display: none;
		}

		.targets .num {
			text-align: left;
		}

		.lbl {
			display: inline-block;
			width: 4.5rem;
			color: var(--ink-soft);
			font-size: var(--step--1);
		}

		.targets .row-note {
			margin-left: 4.5rem;
		}

		/* Hanging indent so a wrapped plan lines up after its label. */
		.plan {
			padding-left: 4.5rem;
			text-indent: -4.5rem;
		}

		.bucket .row-note {
			margin-left: 0;
		}
	}

	.name {
		font-weight: 600;
	}

	.row-note {
		display: block;
		font-size: var(--step--1);
		color: var(--ink-soft);
		font-weight: 400;
	}


	.arrow {
		display: inline-block;
		width: 1.1em;
		color: var(--accent);
		font-weight: 700;
	}

	.notes {
		display: grid;
		gap: var(--space-2);
	}
</style>
