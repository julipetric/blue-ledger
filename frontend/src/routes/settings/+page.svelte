<script>
	// Settings: edits the settings document (scripts/settings.py): currencies, goals, rules,
	// direction, buckets, benchmark and monthly savings. The document is validated against the
	// book and every problem is shown as one message.
	//
	// With an account that has a book the page reads and validates the document on the server,
	// and Apply stores it with the book. Without one, Apply sends the document to /api/compute
	// and, when it is accepted, keeps it in this browser so every page shows the demo recomputed
	// from it. A signed-in user also finds the account's security controls below
	// the editor, whether or not the settings loaded.
	import { onMount } from 'svelte';
	import { plainJson } from '$lib/api.js';
	import { seriesColors } from '$lib/charts.js';
	import { paletteAt } from '$lib/palette.js';
	import { theme } from '$lib/theme.svelte.js';
	import { auth, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import { account, loadSettings, saveSettings, messagesOf } from '$lib/account.svelte.js';
	import { savedDocument, applyDocument, resetDocument } from '$lib/settings.svelte.js';
	import AccountControls from '$lib/components/AccountControls.svelte';
	import AccountPicker from '$lib/components/AccountPicker.svelte';
	import Status from '$lib/components/Status.svelte';
	import { t, tm } from '$lib/i18n.svelte.js';

	// Labels are message keys, translated where they are rendered.
	const PHASES = [
		{ id: 'grow', label: 'settings.phase.grow' },
		{ id: 'reduce', label: 'settings.phase.reduce' },
		{ id: 'monitor', label: 'settings.phase.monitor' },
		{ id: 'operational', label: 'settings.phase.operational' }
	];
	const RULE_KINDS = [
		{ id: 'max_pct', label: 'settings.kind.max_pct' },
		{ id: 'pct_range', label: 'settings.kind.pct_range' },
		{ id: 'amount_band', label: 'settings.kind.amount_band' }
	];
	const RULE_FIELDS = {
		max_pct: ['cap_pct'],
		pct_range: ['target_pct_low', 'target_pct_high'],
		amount_band: ['floor', 'cap', 'suspended']
	};
	const TARGET_NUMBERS = [
		['start_pct', 'settings.target.start_pct'],
		['target_pct_low', 'settings.target.target_pct_low'],
		['target_pct_high', 'settings.target.target_pct_high'],
		['cap_pct', 'settings.target.cap_pct']
	];

	let draft = $state(null);
	let choices = $state(null);
	let own = $state(false);
	let loadError = $state(null);
	let busy = $state(null);
	let messages = $state([]);
	let outcome = $state(null);
	let applied = $state(false);

	const clone = (v) => JSON.parse(JSON.stringify(v));

	async function load() {
		loadError = null;
		try {
			await initAuth();
			own = isSignedIn() && !auth.needsCode && !!account.book;
			if (own) {
				const loaded = await loadSettings();
				draft = clone(loaded.settings);
				choices = loaded.choices;
			} else {
				const base = await plainJson('settings');
				choices = base.choices;
				draft = clone(savedDocument() ?? base.settings);
			}
		} catch (e) {
			loadError = messagesOf(e).map(tm).join(' ');
		}
	}

	onMount(load);

	// ─── Reading the draft ──────────────────────────────────────────────────

	let lensChoices = $derived(choices?.lenses ?? []);
	let enabledLenses = $derived(lensChoices.filter((l) => draft?.lenses.includes(l.id)));
	// Read through the active theme so the colour pickers preview the palette of the current sheet.
	let palette = $derived((theme.current, seriesColors()));
	let bucketIds = $derived(draft ? Object.keys(draft.buckets) : []);
	let bucketsWithoutTarget = $derived(bucketIds.filter((b) => !(b in draft.targets)));
	const bucketLabel = (id) => draft.buckets[id]?.label ?? id;

	function uniqueId(base, taken) {
		const stem = (base.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'item').slice(0, 34);
		let id = stem;
		for (let n = 2; taken.includes(id); n++) id = `${stem}_${n}`;
		return id;
	}

	// ─── Editing the draft ──────────────────────────────────────────────────

	function touched() {
		applied = false;
		outcome = null;
	}

	function toggleLens(id, on) {
		const next = on ? [...draft.lenses, id] : draft.lenses.filter((l) => l !== id);
		draft.lenses = lensChoices.map((l) => l.id).filter((l) => next.includes(l));
		if (!draft.lenses.includes(draft.planning_lens)) draft.planning_lens = draft.lenses[0] ?? draft.planning_lens;
	}

	function move(list, i, by) {
		const [item] = list.splice(i, 1);
		list.splice(i + by, 0, item);
		touched();
	}

	function addGoal() {
		const id = uniqueId('goal', draft.goals.map((g) => g.id));
		draft.goals.push({ id, name: t('settings.goal.newName'), amount: 1000, accounts: [], note: '' });
		touched();
	}

	function removeGoal(i) {
		const [goal] = draft.goals.splice(i, 1);
		for (const target of Object.values(draft.targets)) if (target.after_goal === goal.id) target.after_goal = '';
		touched();
	}

	function addRule() {
		const bucket = bucketIds[0] ?? '';
		const id = uniqueId(`${bucket}_rule`, draft.rules.map((r) => r.id));
		draft.rules.push({ id, kind: 'max_pct', bucket, cap_pct: 10, label: '', note: '' });
		touched();
	}

	function removeRule(i) {
		const [rule] = draft.rules.splice(i, 1);
		for (const target of Object.values(draft.targets)) if (target.rule === rule.id) target.rule = '';
		touched();
	}

	function addBucket() {
		const id = uniqueId('new_bucket', bucketIds);
		draft.buckets[id] = { label: t('settings.bucket.newName'), type: '', accounts: [] };
		touched();
	}

	// A bucket's rules and direction are meaningless without it, so they go with it.
	function removeBucket(id) {
		delete draft.buckets[id];
		delete draft.targets[id];
		draft.rules = draft.rules.filter((r) => r.bucket !== id);
		touched();
	}

	function addTarget(bucket) {
		if (bucket) draft.targets[bucket] = { phase: 'monitor' };
		touched();
	}

	function removeTarget(bucket) {
		delete draft.targets[bucket];
		touched();
	}

	// ─── Turning the draft into a document ──────────────────────────────────

	const num = (v) => (v === '' || v == null ? null : Number(v));
	const text = (v) => (typeof v === 'string' && v.trim() !== '' ? v : null);

	/** The document the server expects: blank optional fields dropped, numbers as numbers. */
	function toDocument(d) {
		const doc = {
			lenses: d.lenses,
			planning_lens: d.planning_lens,
			benchmark: d.benchmark,
			savings_per_month: num(d.savings_per_month) ?? 0,
			goals: d.goals.map((g) => {
				const goal = { id: g.id, name: g.name, amount: num(g.amount), accounts: g.accounts };
				if (text(g.note)) goal.note = g.note;
				return goal;
			}),
			rules: d.rules.map((r) => {
				const rule = { id: r.id, kind: r.kind, bucket: r.bucket };
				if (text(r.label)) rule.label = r.label;
				if (text(r.note)) rule.note = r.note;
				for (const key of RULE_FIELDS[r.kind] ?? []) {
					rule[key] = key === 'suspended' ? !!r[key] : num(r[key]);
				}
				return rule;
			}),
			targets: {},
			buckets: {}
		};
		for (const [bucket, entry] of Object.entries(d.targets)) {
			const target = { phase: entry.phase };
			for (const [key] of TARGET_NUMBERS) if (num(entry[key]) !== null) target[key] = num(entry[key]);
			if (text(entry.after_goal)) target.after_goal = entry.after_goal;
			if (text(entry.rule)) target.rule = entry.rule;
			if (text(entry.note)) target.note = entry.note;
			doc.targets[bucket] = target;
		}
		for (const [id, b] of Object.entries(d.buckets)) {
			const bucket = { label: b.label };
			if (text(b.type)) bucket.type = b.type;
			if (text(b.color)) bucket.color = b.color;
			bucket.accounts = b.accounts;
			doc.buckets[id] = bucket;
		}
		return doc;
	}

	// ─── Actions ────────────────────────────────────────────────────────────

	async function apply() {
		busy = 'apply';
		messages = [];
		outcome = null;
		const doc = toDocument($state.snapshot(draft));
		try {
			if (own) {
				const saved = await saveSettings(doc);
				draft = clone(saved.settings);
				choices = saved.choices;
				applied = true;
			} else {
				const result = await applyDocument(doc);
				if (result.ok) applied = true;
				else messages = result.messages;
			}
		} catch (e) {
			messages = messagesOf(e);
		} finally {
			busy = null;
		}
	}

	async function discard() {
		busy = 'discard';
		messages = [];
		touched();
		await load();
		busy = null;
		outcome = 'settings.outcome.discarded';
	}

	async function reset() {
		busy = 'reset';
		messages = [];
		applied = false;
		try {
			const base = await plainJson('settings');
			resetDocument();
			draft = clone(base.settings);
			choices = base.choices;
			outcome = 'settings.outcome.reset';
		} catch (e) {
			messages = messagesOf(e);
		} finally {
			busy = null;
		}
	}
</script>

<svelte:head>
	<title>{t('settings.title')}</title>
</svelte:head>

{#if loadError}
	<div class="panel"><Status state="error" message={loadError} /></div>
{:else if !draft || !choices}
	<div class="panel"><Status state="loading" lines={8} /></div>
{:else}
	<div class="page-head">
		<h1>{t('settings.heading')}</h1>
		<p>
			{t('settings.intro')}
			{#if own}
				{t('settings.intro.own')}
			{:else}
				{t('settings.intro.local')}
			{/if}
		</p>
	</div>

	<form
		class="editor"
		onsubmit={(e) => {
			e.preventDefault();
			apply();
		}}
		oninput={touched}
		onchange={touched}
	>
		<section class="panel" aria-labelledby="cur-h">
			<h2 id="cur-h">{t('settings.currencies.heading')}</h2>
			<p>{t('settings.currencies.intro')}</p>
			<div class="grid">
				<fieldset>
					<legend class="label">{t('settings.currencies.show')}</legend>
					<div class="checks">
						{#each lensChoices as l (l.id)}
							<label>
								<input
									type="checkbox"
									checked={draft.lenses.includes(l.id)}
									disabled={draft.lenses.length === 1 && draft.lenses.includes(l.id)}
									onchange={(e) => toggleLens(l.id, e.currentTarget.checked)}
								/>
								{l.label}
							</label>
						{/each}
					</div>
				</fieldset>
				<div class="field">
					<label for="planning">{t('settings.currencies.plan')}</label>
					<select id="planning" bind:value={draft.planning_lens}>
						{#each enabledLenses as l (l.id)}<option value={l.id}>{l.label}</option>{/each}
					</select>
				</div>
			</div>
		</section>

		<section class="panel" aria-labelledby="sav-h">
			<h2 id="sav-h">{t('settings.savings.heading')}</h2>
			<p>{t('settings.savings.intro')}</p>
			<div class="grid">
				<div class="field">
					<label for="savings">{t('settings.savings.label')}</label>
					<input id="savings" type="number" min="0" step="any" bind:value={draft.savings_per_month} />
				</div>
			</div>
		</section>

		<section class="panel" aria-labelledby="goals-h">
			<header>
				<div>
					<h2 id="goals-h">{t('settings.goals.heading')}</h2>
					<p>{t('settings.goals.intro')}</p>
				</div>
				<button class="btn small" type="button" onclick={addGoal}>{t('settings.goals.add')}</button>
			</header>
			<div class="stack">
				{#each draft.goals as g, i (g.id)}
					<div class="item" role="group" aria-label={t('settings.goal.aria', { n: i + 1, name: g.name })}>
						<div class="grid">
							<div class="field">
								<label for="goal-name-{g.id}">{t('settings.field.name')}</label>
								<input id="goal-name-{g.id}" type="text" maxlength="200" required bind:value={g.name} />
							</div>
							<div class="field">
								<label for="goal-amount-{g.id}">{t('settings.field.amount')}</label>
								<input id="goal-amount-{g.id}" type="number" min="0" step="any" required bind:value={g.amount} />
							</div>
						</div>
						<AccountPicker label={t('settings.goal.accounts')} options={choices.accounts} bind:selected={g.accounts} />
						<div class="field">
							<label for="goal-note-{g.id}">{t('settings.field.note')}</label>
							<input id="goal-note-{g.id}" type="text" maxlength="200" bind:value={g.note} />
						</div>
						<div class="actions">
							<button class="btn small" type="button" disabled={i === 0} onclick={() => move(draft.goals, i, -1)}>
								{t('settings.move.up')}
							</button>
							<button
								class="btn small"
								type="button"
								disabled={i === draft.goals.length - 1}
								onclick={() => move(draft.goals, i, 1)}
							>
								{t('settings.move.down')}
							</button>
							<button class="btn small danger" type="button" onclick={() => removeGoal(i)}>{t('settings.goal.remove')}</button>
						</div>
					</div>
				{:else}
					<p class="empty">
							{t('settings.goals.empty')}
							<button class="btn small" type="button" onclick={addGoal}>{t('settings.goals.add')}</button>
						</p>
				{/each}
			</div>
		</section>

		<section class="panel" aria-labelledby="rules-h">
			<header>
				<div>
					<h2 id="rules-h">{t('settings.rules.heading')}</h2>
					<p>{t('settings.rules.intro')}</p>
				</div>
				<button class="btn small" type="button" disabled={bucketIds.length === 0} onclick={addRule}>{t('settings.rules.add')}</button>
			</header>
			<div class="stack">
				{#each draft.rules as r, i (r.id)}
					<div class="item" role="group" aria-label={t('settings.rule.aria', { n: i + 1, name: r.label || r.id })}>
						<div class="grid">
							<div class="field">
								<label for="rule-label-{r.id}">{t('settings.field.label')}</label>
								<input id="rule-label-{r.id}" type="text" maxlength="200" bind:value={r.label} />
							</div>
							<div class="field">
								<label for="rule-bucket-{r.id}">{t('settings.rule.bucket')}</label>
								<select id="rule-bucket-{r.id}" bind:value={r.bucket}>
									{#each bucketIds as b (b)}<option value={b}>{bucketLabel(b)}</option>{/each}
								</select>
							</div>
							<div class="field">
								<label for="rule-kind-{r.id}">{t('settings.rule.kind')}</label>
								<select id="rule-kind-{r.id}" bind:value={r.kind}>
									{#each RULE_KINDS as k (k.id)}<option value={k.id}>{t(k.label)}</option>{/each}
								</select>
							</div>
							{#if r.kind === 'max_pct'}
								<div class="field">
									<label for="rule-cap-{r.id}">{t('settings.target.cap_pct')}</label>
									<input id="rule-cap-{r.id}" type="number" min="0" max="100" step="any" bind:value={r.cap_pct} />
								</div>
							{:else if r.kind === 'pct_range'}
								<div class="field">
									<label for="rule-low-{r.id}">{t('settings.rule.from')}</label>
									<input id="rule-low-{r.id}" type="number" min="0" max="100" step="any" bind:value={r.target_pct_low} />
								</div>
								<div class="field">
									<label for="rule-high-{r.id}">{t('settings.rule.to')}</label>
									<input id="rule-high-{r.id}" type="number" min="0" max="100" step="any" bind:value={r.target_pct_high} />
								</div>
							{:else}
								<div class="field">
									<label for="rule-floor-{r.id}">{t('settings.rule.floor')}</label>
									<input id="rule-floor-{r.id}" type="number" min="0" step="any" bind:value={r.floor} />
								</div>
								<div class="field">
									<label for="rule-capamt-{r.id}">{t('settings.rule.cap')}</label>
									<input id="rule-capamt-{r.id}" type="number" min="0" step="any" bind:value={r.cap} />
								</div>
							{/if}
						</div>
						{#if r.kind === 'amount_band'}
							<label class="check">
								<input type="checkbox" bind:checked={r.suspended} />
								{t('settings.rule.suspend')}
							</label>
						{/if}
						<div class="field">
							<label for="rule-note-{r.id}">{t('settings.field.note')}</label>
							<input id="rule-note-{r.id}" type="text" maxlength="200" bind:value={r.note} />
						</div>
						<div class="actions">
							<button class="btn small danger" type="button" onclick={() => removeRule(i)}>{t('settings.rule.remove')}</button>
						</div>
					</div>
				{:else}
					<p class="empty">
							{t('settings.rules.empty')}
							<button class="btn small" type="button" disabled={bucketIds.length === 0} onclick={addRule}>{t('settings.rules.add')}</button>
						</p>
				{/each}
			</div>
		</section>

		<section class="panel" aria-labelledby="dir-h">
			<header>
				<div>
					<h2 id="dir-h">{t('settings.direction.heading')}</h2>
					<p>{t('settings.direction.intro')}</p>
				</div>
				<div class="field add-target">
					<label for="add-target">{t('settings.direction.addFor')}</label>
					<select
						id="add-target"
						disabled={bucketsWithoutTarget.length === 0}
						value=""
						onchange={(e) => {
							addTarget(e.currentTarget.value);
							e.currentTarget.value = '';
						}}
					>
						<option value="">{bucketsWithoutTarget.length === 0 ? t('settings.direction.all') : t('settings.direction.choose')}</option>
						{#each bucketsWithoutTarget as b (b)}<option value={b}>{bucketLabel(b)}</option>{/each}
					</select>
				</div>
			</header>
			<div class="stack">
				{#each Object.keys(draft.targets) as b (b)}
					{@const tg = draft.targets[b]}
					<div class="item" role="group" aria-label={t('settings.direction.aria', { name: bucketLabel(b) })}>
						<h3>{bucketLabel(b)}</h3>
						<div class="grid">
							<div class="field">
								<label for="t-phase-{b}">{t('settings.direction.phase')}</label>
								<select id="t-phase-{b}" bind:value={tg.phase}>
									{#each PHASES as p (p.id)}<option value={p.id}>{t(p.label)}</option>{/each}
								</select>
							</div>
							{#each TARGET_NUMBERS as [key, label] (key)}
								<div class="field">
									<label for="t-{key}-{b}">{t(label)}</label>
									<input id="t-{key}-{b}" type="number" min="0" max="100" step="any" bind:value={tg[key]} />
								</div>
							{/each}
							<div class="field">
								<label for="t-goal-{b}">{t('settings.direction.afterGoal')}</label>
								<select id="t-goal-{b}" bind:value={tg.after_goal}>
									<option value="">{t('settings.direction.none')}</option>
									{#each draft.goals as g (g.id)}<option value={g.id}>{g.name}</option>{/each}
								</select>
							</div>
							<div class="field">
								<label for="t-rule-{b}">{t('settings.direction.followsRule')}</label>
								<select id="t-rule-{b}" bind:value={tg.rule}>
									<option value="">{t('settings.direction.none')}</option>
									{#each draft.rules as r (r.id)}<option value={r.id}>{r.label || r.id}</option>{/each}
								</select>
							</div>
						</div>
						<div class="field">
							<label for="t-note-{b}">{t('settings.field.note')}</label>
							<input id="t-note-{b}" type="text" maxlength="200" bind:value={tg.note} />
						</div>
						<div class="actions">
							<button class="btn small danger" type="button" onclick={() => removeTarget(b)}>{t('settings.direction.remove')}</button>
						</div>
					</div>
				{:else}
					<p class="empty">{t('settings.direction.empty')}</p>
				{/each}
			</div>
		</section>

		<section class="panel" aria-labelledby="buckets-h">
			<header>
				<div>
					<h2 id="buckets-h">{t('settings.buckets.heading')}</h2>
					<p>{t('settings.buckets.intro')}</p>
				</div>
				<button class="btn small" type="button" onclick={addBucket}>{t('settings.buckets.add')}</button>
			</header>
			<div class="stack">
				{#each bucketIds as b, bi (b)}
					{@const bucket = draft.buckets[b]}
					<div class="item" role="group" aria-label={t('settings.bucket.aria', { name: bucket.label })}>
						<div class="grid">
							<div class="field">
								<label for="b-label-{b}">{t('settings.field.label')}</label>
								<input id="b-label-{b}" type="text" maxlength="200" required bind:value={bucket.label} />
							</div>
							<div class="field">
								<label for="b-type-{b}">{t('settings.bucket.type')}</label>
								<input id="b-type-{b}" type="text" maxlength="200" bind:value={bucket.type} />
							</div>
							<div class="field">
								<label for="b-color-{b}">{t('settings.bucket.colour')}</label>
								<input
									id="b-color-{b}"
									type="color"
									value={bucket.color ?? paletteAt(palette, bi)}
									oninput={(e) => (bucket.color = e.currentTarget.value)}
								/>
							</div>
						</div>
						<AccountPicker label={t('settings.bucket.accounts')} options={choices.accounts} bind:selected={bucket.accounts} />
						<div class="actions">
							<button class="btn small danger" type="button" onclick={() => removeBucket(b)}>{t('settings.bucket.remove')}</button>
						</div>
					</div>
				{:else}
					<p class="empty">
							{t('settings.buckets.empty')}
							<button class="btn small" type="button" onclick={addBucket}>{t('settings.buckets.add')}</button>
						</p>
				{/each}
			</div>
		</section>

		<section class="panel" aria-labelledby="bench-h">
			<h2 id="bench-h">{t('settings.benchmark.heading')}</h2>
			<p>{t('settings.benchmark.intro')}</p>
			<div class="grid">
				<div class="field">
					<label for="benchmark">{t('settings.benchmark.label')}</label>
					<select id="benchmark" bind:value={draft.benchmark}>
						{#each choices.benchmarks as b (b.id)}<option value={b.id}>{b.label}</option>{/each}
					</select>
				</div>
			</div>
		</section>

		<div class="bar">
			<div class="feedback">
				{#if messages.length > 0}
					<div class="notice alert" role="alert">
						<p>{t('settings.errors.heading')}</p>
						<ul>
							{#each messages as m}<li>{tm(m)}</li>{/each}
						</ul>
					</div>
				{/if}
				<p class="notice ok" role="status" hidden={!(applied || outcome)}>
					{applied ? (own ? t('settings.applied.own') : t('settings.applied.local')) : outcome ? t(outcome) : ''}
				</p>
			</div>
			<div class="actions">
				<button class="btn primary" type="submit" disabled={busy !== null}>
					{busy === 'apply' ? t('settings.apply.busy') : applied ? t('settings.apply.done') : t('settings.apply')}
				</button>
				<button class="btn" type="button" disabled={busy !== null} onclick={discard}>{t('settings.discard')}</button>
				{#if !own}
					<button class="btn" type="button" disabled={busy !== null} onclick={reset}>{t('settings.reset')}</button>
				{/if}
			</div>
		</div>
	</form>
{/if}

{#if isSignedIn() && !auth.needsCode}
	<div class="editor">
		<AccountControls />
	</div>
{/if}

<style>
	.editor {
		max-width: 56rem;
	}

	.stack {
		display: grid;
		gap: var(--space-4);
	}

	/* A goal, rule, direction or bucket is a flat tile inside its panel. */
	.item {
		display: grid;
		gap: var(--space-4);
		padding: var(--space-4);
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-control);
		background: var(--band);
	}

	.item h3 {
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 650;
		letter-spacing: -0.02em;
	}

	/* Two columns of fields; one column below 40rem. */
	.grid {
		display: grid;
		gap: var(--space-4);
		grid-template-columns: repeat(2, minmax(0, 1fr));
	}

	.grid > fieldset {
		grid-column: 1 / -1;
	}

	@media (max-width: 40rem) {
		.grid {
			grid-template-columns: minmax(0, 1fr);
		}
	}

	fieldset {
		min-width: 0;
		margin: 0;
		padding: 0;
		border: 0;
	}

	legend.label {
		margin-bottom: var(--space-2);
		padding: 0;
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
	}

	.checks {
		display: flex;
		flex-wrap: wrap;
		gap: var(--space-2) var(--space-3);
	}

	.checks label,
	.check {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
	}

	/* A currency is a toggle chip: its border and tint show whether it is on. */
	.checks label {
		min-height: var(--control-height);
		padding: 0 var(--space-3);
		border: var(--rule-width) solid var(--control-border);
		border-radius: var(--radius-control);
		background: var(--sheet);
		cursor: pointer;
	}

	.checks label:has(input:checked) {
		border-color: var(--accent);
		background: var(--accent-wash);
	}

	.checks label:has(input:focus-visible) {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}

	.item .actions .danger {
		margin-left: auto;
	}

	.add-target {
		min-width: 14rem;
	}

	.empty {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		gap: var(--space-2) var(--space-3);
		padding: var(--space-4);
		border: var(--rule-width) dashed var(--rule);
		border-radius: var(--radius-control);
		color: var(--ink-soft);
	}

	/* The action bar stays at the foot of the window while the form scrolls, so applying is
	   always one click away; the outcome of the last action shows inside it. */
	.bar {
		position: sticky;
		bottom: var(--space-3);
		z-index: 5;
		display: grid;
		gap: var(--space-3);
		margin-top: var(--space-5);
		padding: var(--space-3) var(--space-4);
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-panel);
		background: var(--sheet);
		box-shadow: var(--shadow-panel);
	}

	.feedback {
		display: grid;
		gap: var(--space-2);
		max-height: 40vh;
		overflow-y: auto;
	}

	.feedback:not(:has(> :not([hidden]))) {
		display: none;
	}

	.bar [hidden] {
		display: none;
	}

	/* On a phone the bar is one compact row: the primary action takes the remaining width and
	   the secondary actions are small buttons beside it. A longer translation wraps the
	   secondary actions onto a second row. The bar clears the home indicator. */
	@media (max-width: 30rem) {
		.bar {
			bottom: 0;
			gap: var(--space-2);
			margin-top: var(--space-4);
			padding: var(--space-2) var(--space-3);
			padding-bottom: calc(var(--space-2) + env(safe-area-inset-bottom));
		}

		.bar .actions {
			gap: var(--space-2);
		}

		.bar .actions .btn {
			flex: none;
			min-height: var(--control-height-small);
			padding: 0 var(--space-3);
			font-size: var(--step--1);
		}

		.bar .actions .btn.primary {
			flex: 1 1 8rem;
			min-height: var(--control-height);
			font-size: inherit;
		}
	}
</style>
