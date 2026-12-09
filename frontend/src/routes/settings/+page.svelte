<script>
	// Settings: edits the settings document (scripts/settings.py): currencies, goals, rules,
	// direction, buckets, benchmark and monthly savings. The document is validated against the
	// book and every problem is shown as one message.
	//
	// With an account that has a book the page reads and validates the document on the server,
	// and Apply stores it with the book. Without one, Apply sends the document to /api/compute
	// and, when it is accepted, keeps it in this browser so every page shows the demo recomputed
	// from it. A signed-in user also finds the account's security and deletion controls below
	// the editor, whether or not the settings loaded.
	import { onMount } from 'svelte';
	import { plainJson } from '$lib/api.js';
	import { auth, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import { account, loadSettings, saveSettings, messagesOf } from '$lib/account.svelte.js';
	import { savedDocument, applyDocument, resetDocument } from '$lib/settings.svelte.js';
	import AccountControls from '$lib/components/AccountControls.svelte';
	import AccountPicker from '$lib/components/AccountPicker.svelte';
	import Status from '$lib/components/Status.svelte';

	const PHASES = [
		{ id: 'grow', label: 'Grow' },
		{ id: 'reduce', label: 'Reduce' },
		{ id: 'monitor', label: 'Watch the cap' },
		{ id: 'operational', label: 'Operational' }
	];
	const RULE_KINDS = [
		{ id: 'max_pct', label: 'Share at most' },
		{ id: 'pct_range', label: 'Share within a range' },
		{ id: 'amount_band', label: 'Amount within a band' }
	];
	const RULE_FIELDS = {
		max_pct: ['cap_pct'],
		pct_range: ['target_pct_low', 'target_pct_high'],
		amount_band: ['floor', 'cap', 'suspended']
	};
	const TARGET_NUMBERS = [
		['start_pct', 'Starting share (%)'],
		['target_pct_low', 'Target from (%)'],
		['target_pct_high', 'Target to (%)'],
		['cap_pct', 'Cap (%)']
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
			loadError = messagesOf(e).join(' ');
		}
	}

	onMount(load);

	// ─── Reading the draft ──────────────────────────────────────────────────

	let lensChoices = $derived(choices?.lenses ?? []);
	let enabledLenses = $derived(lensChoices.filter((l) => draft?.lenses.includes(l.id)));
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
		draft.goals.push({ id, name: 'New goal', amount: 1000, accounts: [], note: '' });
		touched();
	}

	function removeGoal(i) {
		const [goal] = draft.goals.splice(i, 1);
		for (const t of Object.values(draft.targets)) if (t.after_goal === goal.id) t.after_goal = '';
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
		for (const t of Object.values(draft.targets)) if (t.rule === rule.id) t.rule = '';
		touched();
	}

	function addBucket() {
		const id = uniqueId('new_bucket', bucketIds);
		draft.buckets[id] = { label: 'New bucket', type: '', color: '#3b82f6', accounts: [] };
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
		for (const [bucket, t] of Object.entries(d.targets)) {
			const target = { phase: t.phase };
			for (const [key] of TARGET_NUMBERS) if (num(t[key]) !== null) target[key] = num(t[key]);
			if (text(t.after_goal)) target.after_goal = t.after_goal;
			if (text(t.rule)) target.rule = t.rule;
			if (text(t.note)) target.note = t.note;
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
		outcome = 'Changes discarded.';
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
			outcome = 'Demo settings restored.';
		} catch (e) {
			messages = messagesOf(e);
		} finally {
			busy = null;
		}
	}
</script>

<svelte:head>
	<title>Settings | Blue Ledger</title>
</svelte:head>

{#if loadError}
	<Status state="error" message={loadError} />
{:else if !draft || !choices}
	<Status state="loading" lines={8} />
{:else}
	<div class="page-head">
		<h1>Settings</h1>
		<p>
			Currencies, goals, rules and buckets that shape every page.
			{#if own}
				Applied settings are stored with your portfolio on the server, encrypted at rest.
			{:else}
				Applied settings are kept in this browser and the pages are recomputed from them; the demo data does not change.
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
		<section class="section" aria-labelledby="cur-h">
			<h2 id="cur-h">Currencies</h2>
			<p>Choose the currencies the pages show, and the one your goals and rules are measured in.</p>
			<div class="card stack">
				<fieldset>
					<legend class="label">Show amounts in</legend>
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
				<div class="field narrow">
					<label for="planning">Plan currency</label>
					<select id="planning" bind:value={draft.planning_lens}>
						{#each enabledLenses as l (l.id)}<option value={l.id}>{l.label}</option>{/each}
					</select>
				</div>
			</div>
		</section>

		<section class="section" aria-labelledby="sav-h">
			<h2 id="sav-h">Monthly savings</h2>
			<p>What you set aside each month, in the plan currency. Goal estimates use it.</p>
			<div class="card">
				<div class="field narrow">
					<label for="savings">Savings per month</label>
					<input id="savings" type="number" min="0" step="any" bind:value={draft.savings_per_month} />
				</div>
			</div>
		</section>

		<section class="section" aria-labelledby="goals-h">
			<header>
				<div>
					<h2 id="goals-h">Goals</h2>
					<p>Goals are funded in the order listed. An account counts towards one goal.</p>
				</div>
				<button class="btn small" type="button" onclick={addGoal}>Add goal</button>
			</header>
			<div class="stack">
				{#each draft.goals as g, i (g.id)}
					<div class="card item" role="group" aria-label="Goal {i + 1}: {g.name}">
						<div class="grid">
							<div class="field">
								<label for="goal-name-{g.id}">Name</label>
								<input id="goal-name-{g.id}" type="text" maxlength="200" required bind:value={g.name} />
							</div>
							<div class="field">
								<label for="goal-amount-{g.id}">Amount</label>
								<input id="goal-amount-{g.id}" type="number" min="0" step="any" required bind:value={g.amount} />
							</div>
						</div>
						<AccountPicker label="Accounts that count" options={choices.accounts} bind:selected={g.accounts} />
						<div class="field">
							<label for="goal-note-{g.id}">Note</label>
							<input id="goal-note-{g.id}" type="text" maxlength="200" bind:value={g.note} />
						</div>
						<div class="actions">
							<button class="btn small" type="button" disabled={i === 0} onclick={() => move(draft.goals, i, -1)}>
								Move up
							</button>
							<button
								class="btn small"
								type="button"
								disabled={i === draft.goals.length - 1}
								onclick={() => move(draft.goals, i, 1)}
							>
								Move down
							</button>
							<button class="btn small danger" type="button" onclick={() => removeGoal(i)}>Remove goal</button>
						</div>
					</div>
				{:else}
					<p class="muted">No goals yet.</p>
				{/each}
			</div>
		</section>

		<section class="section" aria-labelledby="rules-h">
			<header>
				<div>
					<h2 id="rules-h">Rules</h2>
					<p>Limits the portfolio is checked against. Each rule applies to one bucket.</p>
				</div>
				<button class="btn small" type="button" disabled={bucketIds.length === 0} onclick={addRule}>Add rule</button>
			</header>
			<div class="stack">
				{#each draft.rules as r, i (r.id)}
					<div class="card item" role="group" aria-label="Rule {i + 1}: {r.label || r.id}">
						<div class="grid">
							<div class="field">
								<label for="rule-label-{r.id}">Label</label>
								<input id="rule-label-{r.id}" type="text" maxlength="200" bind:value={r.label} />
							</div>
							<div class="field">
								<label for="rule-bucket-{r.id}">Bucket</label>
								<select id="rule-bucket-{r.id}" bind:value={r.bucket}>
									{#each bucketIds as b (b)}<option value={b}>{bucketLabel(b)}</option>{/each}
								</select>
							</div>
							<div class="field">
								<label for="rule-kind-{r.id}">Kind</label>
								<select id="rule-kind-{r.id}" bind:value={r.kind}>
									{#each RULE_KINDS as k (k.id)}<option value={k.id}>{k.label}</option>{/each}
								</select>
							</div>
							{#if r.kind === 'max_pct'}
								<div class="field">
									<label for="rule-cap-{r.id}">Cap (%)</label>
									<input id="rule-cap-{r.id}" type="number" min="0" max="100" step="any" bind:value={r.cap_pct} />
								</div>
							{:else if r.kind === 'pct_range'}
								<div class="field">
									<label for="rule-low-{r.id}">From (%)</label>
									<input id="rule-low-{r.id}" type="number" min="0" max="100" step="any" bind:value={r.target_pct_low} />
								</div>
								<div class="field">
									<label for="rule-high-{r.id}">To (%)</label>
									<input id="rule-high-{r.id}" type="number" min="0" max="100" step="any" bind:value={r.target_pct_high} />
								</div>
							{:else}
								<div class="field">
									<label for="rule-floor-{r.id}">Floor</label>
									<input id="rule-floor-{r.id}" type="number" min="0" step="any" bind:value={r.floor} />
								</div>
								<div class="field">
									<label for="rule-capamt-{r.id}">Cap</label>
									<input id="rule-capamt-{r.id}" type="number" min="0" step="any" bind:value={r.cap} />
								</div>
							{/if}
						</div>
						{#if r.kind === 'amount_band'}
							<label class="check">
								<input type="checkbox" bind:checked={r.suspended} />
								Suspend this rule
							</label>
						{/if}
						<div class="field">
							<label for="rule-note-{r.id}">Note</label>
							<input id="rule-note-{r.id}" type="text" maxlength="200" bind:value={r.note} />
						</div>
						<div class="actions">
							<button class="btn small danger" type="button" onclick={() => removeRule(i)}>Remove rule</button>
						</div>
					</div>
				{:else}
					<p class="muted">No rules yet.</p>
				{/each}
			</div>
		</section>

		<section class="section" aria-labelledby="dir-h">
			<header>
				<div>
					<h2 id="dir-h">Direction</h2>
					<p>Where each bucket is headed. Leave a field blank when it does not apply.</p>
				</div>
				<div class="field add-target">
					<label for="add-target">Add direction for</label>
					<select
						id="add-target"
						disabled={bucketsWithoutTarget.length === 0}
						value=""
						onchange={(e) => {
							addTarget(e.currentTarget.value);
							e.currentTarget.value = '';
						}}
					>
						<option value="">{bucketsWithoutTarget.length === 0 ? 'Every bucket has one' : 'Choose a bucket'}</option>
						{#each bucketsWithoutTarget as b (b)}<option value={b}>{bucketLabel(b)}</option>{/each}
					</select>
				</div>
			</header>
			<div class="stack">
				{#each Object.keys(draft.targets) as b (b)}
					{@const t = draft.targets[b]}
					<div class="card item" role="group" aria-label="Direction for {bucketLabel(b)}">
						<h3>{bucketLabel(b)}</h3>
						<div class="grid">
							<div class="field">
								<label for="t-phase-{b}">Phase</label>
								<select id="t-phase-{b}" bind:value={t.phase}>
									{#each PHASES as p (p.id)}<option value={p.id}>{p.label}</option>{/each}
								</select>
							</div>
							{#each TARGET_NUMBERS as [key, label] (key)}
								<div class="field">
									<label for="t-{key}-{b}">{label}</label>
									<input id="t-{key}-{b}" type="number" min="0" max="100" step="any" bind:value={t[key]} />
								</div>
							{/each}
							<div class="field">
								<label for="t-goal-{b}">Starts after goal</label>
								<select id="t-goal-{b}" bind:value={t.after_goal}>
									<option value="">None</option>
									{#each draft.goals as g (g.id)}<option value={g.id}>{g.name}</option>{/each}
								</select>
							</div>
							<div class="field">
								<label for="t-rule-{b}">Follows rule</label>
								<select id="t-rule-{b}" bind:value={t.rule}>
									<option value="">None</option>
									{#each draft.rules as r (r.id)}<option value={r.id}>{r.label || r.id}</option>{/each}
								</select>
							</div>
						</div>
						<div class="field">
							<label for="t-note-{b}">Note</label>
							<input id="t-note-{b}" type="text" maxlength="200" bind:value={t.note} />
						</div>
						<div class="actions">
							<button class="btn small danger" type="button" onclick={() => removeTarget(b)}>Remove direction</button>
						</div>
					</div>
				{:else}
					<p class="muted">No direction set.</p>
				{/each}
			</div>
		</section>

		<section class="section" aria-labelledby="buckets-h">
			<header>
				<div>
					<h2 id="buckets-h">Buckets</h2>
					<p>Groups of accounts. Removing a bucket also removes its rules and direction.</p>
				</div>
				<button class="btn small" type="button" onclick={addBucket}>Add bucket</button>
			</header>
			<div class="stack">
				{#each bucketIds as b (b)}
					{@const bucket = draft.buckets[b]}
					<div class="card item" role="group" aria-label="Bucket {bucket.label}">
						<div class="grid">
							<div class="field">
								<label for="b-label-{b}">Label</label>
								<input id="b-label-{b}" type="text" maxlength="200" required bind:value={bucket.label} />
							</div>
							<div class="field">
								<label for="b-type-{b}">Type</label>
								<input id="b-type-{b}" type="text" maxlength="200" bind:value={bucket.type} />
							</div>
							<div class="field">
								<label for="b-color-{b}">Colour</label>
								<input id="b-color-{b}" type="color" bind:value={bucket.color} />
							</div>
						</div>
						<AccountPicker label="Accounts in this bucket" options={choices.accounts} bind:selected={bucket.accounts} />
						<div class="actions">
							<button class="btn small danger" type="button" onclick={() => removeBucket(b)}>Remove bucket</button>
						</div>
					</div>
				{:else}
					<p class="muted">No buckets yet.</p>
				{/each}
			</div>
		</section>

		<section class="section" aria-labelledby="bench-h">
			<h2 id="bench-h">Benchmark</h2>
			<p>The yardstick the performance pages compare the portfolio with.</p>
			<div class="card">
				<div class="field narrow">
					<label for="benchmark">Compare with</label>
					<select id="benchmark" bind:value={draft.benchmark}>
						{#each choices.benchmarks as b (b.id)}<option value={b.id}>{b.label}</option>{/each}
					</select>
				</div>
			</div>
		</section>

		<div class="section bar">
			{#if messages.length > 0}
				<div class="notice alert" role="alert">
					<p>The settings were not applied:</p>
					<ul>
						{#each messages as m}<li>{m}</li>{/each}
					</ul>
				</div>
			{/if}
			<p class="notice ok" role="status" hidden={!(applied || outcome)}>
				{applied ? (own ? 'Settings applied and stored with your portfolio.' : 'Settings applied. The pages show the recomputed views.') : outcome}
			</p>
			<div class="actions">
				<button class="btn primary" type="submit" disabled={busy !== null}>
					{busy === 'apply' ? 'Applying…' : applied ? 'Settings applied' : 'Apply settings'}
				</button>
				<button class="btn" type="button" disabled={busy !== null} onclick={discard}>Discard changes</button>
				{#if !own}
					<button class="btn" type="button" disabled={busy !== null} onclick={reset}>Reset demo</button>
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

	.item {
		display: grid;
		gap: var(--space-4);
	}

	.grid {
		display: grid;
		gap: var(--space-4);
		grid-template-columns: repeat(auto-fit, minmax(11rem, 1fr));
	}

	.narrow {
		max-width: 20rem;
	}

	fieldset {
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
		gap: var(--space-2) var(--space-5);
	}

	.checks label,
	.check {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
	}

	.add-target {
		min-width: 14rem;
	}

	.bar {
		display: grid;
		gap: var(--space-4);
	}

	.bar [hidden] {
		display: none;
	}
</style>
