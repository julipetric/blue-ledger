<script>
	// Goals: the savings goals in funding order, the direction of every bucket, and the notes
	// of the plan. Gaps, ETAs, progress and phases are computed by the API and only rendered
	// here; goals and targets are iterated as the API returns them, so the view carries no
	// plan-specific names.
	//
	//   /api/goals    {lens, savings_per_month, goals: [{id, name, amount, current, gap,
	//                  pct_filled, done, eta_months, accounts, note}]}
	//   /api/targets  [{bucket, display_name, current_pct, current_value, target_low, target_high,
	//                  cap_pct, arrow, phase, phase_label, show_progress_bar,
	//                  progress_toward_target, note}]
	import { onMount } from 'svelte';
	import { t } from '$lib/i18n.svelte.js';
	import { getAll } from '$lib/api.js';
	import { money, pct, noteLines, humanize, lensOf, planningLens } from '$lib/format.js';
	import Status from '$lib/components/Status.svelte';

	let d = $state(null);
	let error = $state(null);

	onMount(async () => {
		try {
			d = await getAll(['goals', 'targets', 'display']);
		} catch (e) {
			error = e.message;
		}
	});

	let lens = $derived(d ? (lensOf(d.display, d.goals.lens) ?? planningLens(d.display)) : null);
	let goals = $derived(d?.goals.goals ?? []);
	let notes = $derived(noteLines(d?.display.notes));

	const estimate = (g) => (g.eta_months != null ? t('goals.eta', { count: Math.round(g.eta_months) }) : null);

	const PHASES = {
		grow: 'goals.phase.grow',
		reduce: 'goals.phase.reduce',
		monitor: 'goals.phase.monitor',
		operational: 'goals.phase.operational'
	};
	const ARROWS = { up: '↑', down: '↓', check: '✓' };

	// phase_label is "<phase>" or "<phase> · <condition>"; the condition reads as a clause.
	function phaseText(row) {
		const [, ...rest] = row.phase_label.split(' · ');
		const phase = PHASES[row.phase] ? t(PHASES[row.phase]) : humanize(row.phase);
		// A monitored bucket's condition repeats its cap, already shown in the Target column.
		if (row.phase === 'monitor' || rest.length === 0) return phase;
		return t('goals.phase.withCondition', { phase, condition: rest.join(', ') });
	}

	function targetText(row) {
		if (row.target_low != null && row.target_high != null) return t('goals.target.range', { low: row.target_low, high: row.target_high });
		if (row.cap_pct != null) return t('goals.target.atMost', { cap: row.cap_pct });
		return '—';
	}
</script>

<svelte:head>
	<title>{t('goals.title')} | Blue Ledger</title>
</svelte:head>

{#if error}
	<Status state="error" message={error} />
{:else if !d}
	<Status state="loading" lines={8} />
{:else}
	<div class="page-head">
		<h1>{t('goals.heading')}</h1>
		<p>{t('goals.intro')}</p>
	</div>

	<section class="section" aria-labelledby="goals-h">
		<h2 id="goals-h">{t('goals.sequence.heading')}</h2>
		{#if goals.length === 0}
			<Status state="empty" message={t('goals.empty')} />
		{:else}
			<ol class="goals">
				{#each goals as g, i (g.id)}
					{@const f = Math.max(0, Math.min(100, g.pct_filled ?? 0))}
					<li class:done={g.done}>
						<span class="step" aria-hidden="true">{g.done ? '✓' : i + 1}</span>
						<div class="body">
							<div class="title">
								<h3>{g.name}</h3>
								{#if g.done}<span class="tag done">{t('goals.reached')}</span>{/if}
							</div>
							<p>
								<strong>{money(g.current, lens)}</strong>
								<span class="muted">{t('goals.of', { amount: money(g.amount, lens) })}</span>{#if !g.done && estimate(g)},
									<strong>{estimate(g)}</strong>{/if}.
							</p>
							<div class="track" role="progressbar" aria-label={t('goals.fundedAria', { name: g.name })} aria-valuenow={Math.round(f)} aria-valuemin="0" aria-valuemax="100">
								<div class="fill" class:full={g.done} style="width: {f}%"></div>
							</div>
							<p class="muted small">
								{g.done ? t('goals.funded') : t('goals.toGo', { gap: money(g.gap, lens), pct: pct(f, 0) })}
							</p>
							{#if g.note}<p class="note">{g.note}</p>{/if}
						</div>
					</li>
				{/each}
			</ol>
			{#if d.goals.savings_per_month}
				<p class="muted small estimate">
					{t('goals.estimateNote', { amount: money(d.goals.savings_per_month, lens) })}
				</p>
			{/if}
		{/if}
	</section>

	{#if d.targets.length > 0}
		<section class="section" aria-labelledby="tg-h">
			<h2 id="tg-h">{t('goals.direction.heading')}</h2>
			<p class="lead">{t('goals.direction.lead')}</p>
			<ul class="targets">
				<li class="cols" aria-hidden="true">
					<span>{t('goals.col.bucket')}</span><span class="num">{t('goals.col.now')}</span><span class="num">{t('goals.col.target')}</span><span>{t('goals.col.plan')}</span>
				</li>
				{#each d.targets as row (row.bucket)}
					<li>
						<div class="bucket">
							<span class="name">{row.display_name}</span>
							{#if row.note}<span class="row-note">{row.note}</span>{/if}
						</div>
						<div class="num">
							<span class="lbl">{t('goals.col.now')}</span>
							{row.current_value != null ? money(row.current_value, lens) : pct(row.current_pct)}
							{#if row.show_progress_bar && row.progress_toward_target != null}
								<span class="row-note">{t('goals.ofTheWay', { pct: pct(row.progress_toward_target, 0) })}</span>
							{/if}
						</div>
						<div class="num"><span class="lbl">{t('goals.col.target')}</span>{targetText(row)}</div>
						<div class="plan">
							<span class="lbl">{t('goals.col.plan')}</span>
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
			<h2 id="notes-h">{t('goals.notes.heading')}</h2>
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

	/* Goals are a sequence, so they carry step numbers on a ruled spine. */
	.goals {
		margin: var(--space-4) 0 0;
		padding: 0;
		list-style: none;
		max-width: 44rem;
	}

	.goals li {
		display: grid;
		grid-template-columns: 2rem 1fr;
		gap: var(--space-4);
		position: relative;
		padding-bottom: var(--space-5);
	}

	.goals li:not(:last-child)::before {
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
