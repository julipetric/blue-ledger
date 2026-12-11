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
	import GoalArt from '$lib/components/art/GoalArt.svelte';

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
	// The goal being funded is the first one not yet reached; the goals after it wait.
	let current = $derived(goals.findIndex((g) => !g.done));

	const estimate = (g) => (g.eta_months != null ? t('goals.eta', { count: Math.round(g.eta_months) }) : null);

	const PHASES = {
		grow: 'goals.phase.grow',
		reduce: 'goals.phase.reduce',
		monitor: 'goals.phase.monitor',
		operational: 'goals.phase.operational'
	};
	// Plan glyphs: 24x24 path data drawn as strokes, in the style of the navigation icons.
	const ARROWS = {
		up: ['M12 19V5', 'M6 11l6-6 6 6'],
		down: ['M12 5v14', 'M6 13l6 6 6-6'],
		check: ['M5 12.5l4.5 4.5L19 7.5']
	};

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
	<div class="panel"><Status state="error" message={error} /></div>
{:else if !d}
	<div class="panel"><Status state="loading" lines={8} /></div>
{:else}
	<div class="page-head">
		<h1>{t('goals.heading')}</h1>
		<p>{t('goals.intro')}</p>
	</div>

	<section class="panel" aria-labelledby="goals-h">
		<h2 id="goals-h">{t('goals.sequence.heading')}</h2>
		{#if goals.length === 0}
			<Status state="empty" art={GoalArt} message={t('goals.empty')} />
		{:else}
			<ol class="goals">
				{#each goals as g, i (g.id)}
					{@const f = Math.max(0, Math.min(100, g.pct_filled ?? 0))}
					{@const state = g.done ? 'done' : i === current ? 'current' : 'waiting'}
					<li class={state}>
						<span class="marker" aria-hidden="true">
							{#if g.done}
								<svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8.5l3.2 3.2L13 4.8" /></svg>
							{:else}{i + 1}{/if}
						</span>
						<div class="body">
							<div class="title">
								<h3>{g.name}</h3>
								{#if g.done}
									<span class="tag done">{t('goals.reached')}</span>
								{:else if state === 'current'}
									<span class="tag">{t('goals.state.current')}</span>
								{:else}
									<span class="tag suspended">{t('goals.state.waiting')}</span>
								{/if}
							</div>
							<div class="figures">
								<p class="funded">
									<strong>{money(g.current, lens)}</strong>
									<span class="muted">{t('goals.of', { amount: money(g.amount, lens) })}</span>
								</p>
								{#if !g.done && estimate(g)}<p class="eta">{estimate(g)}</p>{/if}
							</div>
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
		<section class="panel" aria-labelledby="tg-h">
			<h2 id="tg-h">{t('goals.direction.heading')}</h2>
			<p>{t('goals.direction.lead')}</p>
			<div class="table-scroll">
				<table class="ledger targets">
					<thead>
						<tr>
							<th scope="col">{t('goals.col.bucket')}</th>
							<th scope="col" class="num">{t('goals.col.now')}</th>
							<th scope="col" class="num">{t('goals.col.target')}</th>
							<th scope="col">{t('goals.col.plan')}</th>
						</tr>
					</thead>
					<tbody>
						{#each d.targets as row (row.bucket)}
							<tr>
								<th scope="row">
									{row.display_name}
									{#if row.note}<span class="row-note">{row.note}</span>{/if}
								</th>
								<td class="num">
									{row.current_value != null ? money(row.current_value, lens) : pct(row.current_pct)}
									{#if row.show_progress_bar && row.progress_toward_target != null}
										<span class="row-note">{t('goals.ofTheWay', { pct: pct(row.progress_toward_target, 0) })}</span>
									{/if}
								</td>
								<td class="num">{targetText(row)}</td>
								<td class="plan">
									{#if ARROWS[row.arrow]}
										<span class="arrow {row.arrow}" aria-hidden="true">
											<svg viewBox="0 0 24 24" focusable="false">
												{#each ARROWS[row.arrow] as d}<path {d} />{/each}
											</svg>
										</span>
									{/if}
									<span>{phaseText(row)}</span>
								</td>
							</tr>
						{/each}
					</tbody>
				</table>
			</div>
		</section>
	{/if}

	{#if notes.length > 0}
		<section class="panel notes" aria-labelledby="notes-h">
			<h2 id="notes-h">{t('goals.notes.heading')}</h2>
			<div class="note-list">
				{#each notes as n}
					<p>{#if n.title}<strong>{n.title}.</strong> {/if}{n.text}</p>
				{/each}
			</div>
		</section>
	{/if}
{/if}

<style>
	/* The goals are a sequence, so the list is a vertical timeline: a marker per goal on a spine
	   that is green up to the last goal reached. Done goals carry a check, the goal being funded
	   a ringed number, the rest a plain number. */
	.goals {
		display: grid;
		margin: var(--space-4) 0 0;
		padding: 0;
		list-style: none;
	}

	.goals li {
		position: relative;
		display: grid;
		grid-template-columns: 2.25rem minmax(0, 1fr);
		gap: var(--space-4);
		padding-bottom: var(--space-6);
	}

	.goals li:last-child {
		padding-bottom: 0;
	}

	.goals li:not(:last-child)::before {
		content: '';
		position: absolute;
		left: calc(1.125rem - 1px);
		top: 2.25rem;
		bottom: 0;
		border-left: 2px solid var(--rule);
	}

	.goals li.done:not(:last-child)::before {
		border-left-color: var(--green);
	}

	.marker {
		display: grid;
		place-items: center;
		width: 2.25rem;
		height: 2.25rem;
		border: 2px solid var(--control-border);
		border-radius: 50%;
		background: var(--sheet);
		color: var(--ink-soft);
		font-weight: 700;
	}

	.current .marker {
		border-color: var(--accent);
		background: var(--accent-wash);
		color: var(--accent);
		box-shadow: 0 0 0 3px var(--accent-wash);
	}

	.done .marker {
		border-color: var(--green);
		background: var(--green);
		color: var(--sheet);
	}

	.body {
		display: grid;
		gap: var(--space-2);
		min-width: 0;
		max-width: 44rem;
	}

	.title {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2) var(--space-3);
		min-height: 2.25rem;
	}

	.title h3 {
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 650;
		letter-spacing: -0.02em;
	}

	.waiting .title h3 {
		color: var(--ink-soft);
	}

	/* The funded amount and the estimate are the figures a goal is read by. */
	.figures {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		justify-content: space-between;
		gap: var(--space-1) var(--space-4);
	}

	.funded {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--space-1) var(--space-2);
	}

	.funded strong {
		font-size: var(--step-2);
		font-weight: 650;
		line-height: 1.2;
	}

	.eta {
		font-size: var(--step-1);
		font-weight: 650;
		white-space: nowrap;
	}

	.goals .track {
		height: 0.875rem;
	}

	.fill.full {
		background: var(--green);
	}

	.waiting .fill {
		background: var(--ink-soft);
	}

	.note {
		font-size: var(--step--1);
		color: var(--ink-soft);
	}

	.estimate {
		margin-top: var(--space-5);
	}

	.targets {
		min-width: 34rem;
	}

	.targets th[scope='row'] {
		min-width: 13rem;
	}

	.targets .num {
		width: 9rem;
	}

	.row-note {
		display: block;
		font-size: var(--step--1);
		font-weight: 400;
		color: var(--ink-soft);
	}

	.plan {
		white-space: nowrap;
	}

	/* The arrow is a round badge; its colour follows the direction: up grows, down reduces, the
	   check is on target. The phase word beside it carries the meaning. */
	.arrow {
		display: inline-grid;
		place-items: center;
		width: 1.5rem;
		height: 1.5rem;
		margin-right: var(--space-2);
		border-radius: 50%;
		background: var(--accent-wash);
		color: var(--accent);
		vertical-align: middle;
	}

	.arrow svg {
		width: 1rem;
		height: 1rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 2.25;
		stroke-linecap: round;
		stroke-linejoin: round;
	}

	.arrow.down {
		background: var(--amber-wash);
		color: var(--amber);
	}

	.arrow.check {
		background: var(--green-wash);
		color: var(--green);
	}

	/* Notes from the plan sit quietly: a tinted band without the panel shadow. */
	.notes {
		background: var(--band);
		box-shadow: none;
	}

	.notes .note-list {
		display: grid;
		gap: var(--space-3);
		color: var(--ink);
	}
</style>
