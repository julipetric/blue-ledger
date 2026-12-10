<script>
	// Privacy & data: the person's controls over the assistant, chat history, the activity
	// record, export and deletion, and a plain statement of what the service stores and who
	// processes it. Signed in, the controls read and write `/api/me`. Without an account
	// (including the static demo) the page shows the statement and a prompt to sign in.
	//
	// The statements in "What we store and who processes it" describe the server as built
	// (backend/crypt.py, store.py, assistant.py, guard.py, kv.py); keep them in step with it.
	import { onMount, untrack } from 'svelte';
	import { auth, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import { account, activity, exportAll, savePreferences, messagesOf } from '$lib/account.svelte.js';
	import { downloadText } from '$lib/download.js';
	import { t, formatLocale } from '$lib/i18n.svelte.js';
	import { RETENTION_OPTIONS, activityTime } from '$lib/privacy.js';
	import ConsentPanel from '$lib/components/ConsentPanel.svelte';
	import DeleteAccount from '$lib/components/DeleteAccount.svelte';
	import Status from '$lib/components/Status.svelte';

	let ready = $state(false);

	onMount(async () => {
		await initAuth();
		ready = true;
	});

	let signedIn = $derived(isSignedIn());
	let waitingForCode = $derived(signedIn && auth.needsCode);
	let loading = $derived(!ready || (signedIn && !auth.needsCode && !account.ready && !auth.loadError));
	let controls = $derived(ready && signedIn && !auth.needsCode && account.ready && !!account.preferences);
	let prefs = $derived(account.preferences);
	let enabled = $derived(
		prefs?.assistant_enabled === true && prefs?.consent_version === auth.consentVersion
	);
	let consentOutdated = $derived(prefs?.assistant_enabled === true && !enabled);
	let sandbox = $derived(account.user?.sandbox === true);

	let busy = $state(null);
	let error = $state(null);
	let exported = $state(false);

	/** Runs `action` as the step named `name`, reporting its failure; resolves to whether it succeeded. */
	async function run(name, action) {
		busy = name;
		error = null;
		try {
			await action();
			return true;
		} catch (e) {
			error = messagesOf(e).join(' ');
			return false;
		} finally {
			busy = null;
		}
	}

	// ─── Activity ───────────────────────────────────────────────────────────

	let items = $state([]);
	let next = $state(null);
	let activityLoaded = $state(false);
	let activityError = $state(null);
	let loadingMore = $state(false);
	/** Counts reads of the first page, so an answer that arrives after a newer read is dropped. */
	let reads = 0;

	async function loadActivity() {
		const mine = ++reads;
		activityError = null;
		try {
			const page = await activity();
			if (mine !== reads) return;
			items = page.items;
			next = page.next;
			activityLoaded = true;
		} catch (e) {
			if (mine !== reads) return;
			activityError = messagesOf(e).join(' ');
			activityLoaded = true;
		}
	}

	async function showMore() {
		const mine = reads;
		loadingMore = true;
		activityError = null;
		try {
			const page = await activity(next);
			if (mine !== reads) return;
			items = [...items, ...page.items];
			next = page.next;
		} catch (e) {
			if (mine === reads) activityError = messagesOf(e).join(' ');
		} finally {
			loadingMore = false;
		}
	}

	$effect(() => {
		if (controls) untrack(loadActivity);
	});

	// ─── Controls ───────────────────────────────────────────────────────────

	const turnOff = () =>
		run('assistant', async () => {
			await savePreferences({ assistant_enabled: false });
			await loadActivity();
		});

	/** The option just picked while it is being saved; null otherwise. */
	let picked = $state(null);
	let retention = $derived(picked ?? prefs?.retention);

	// A failed save drops `picked`, so the radios show the stored setting again.
	async function setRetention(value) {
		picked = value;
		await run('retention', async () => {
			await savePreferences({ retention: value });
			await loadActivity();
		});
		picked = null;
	}

		// Messages that embed a link are written with a `{link}` placeholder; the text before and after
	// it is rendered around the anchor, so each language places the link where its grammar wants it.
	const MARK = '\u0001';
	const around = (key) => t(key, { link: MARK }).split(MARK);

	const stamp = () => new Date().toLocaleDateString('en-CA');

	async function download() {
		exported = false;
		const ok = await run('export', async () => {
			downloadText(`blue-ledger-export-${stamp()}.json`, JSON.stringify(await exportAll(), null, 2), 'application/json');
		});
		if (ok) {
			exported = true;
			await loadActivity();
		}
	}
</script>

<svelte:head>
	<title>{t('privacy.title')}</title>
</svelte:head>

<div class="page-head">
	<h1>{t('privacy.heading')}</h1>
	<p>
		What the assistant may do with your portfolio, how long conversations are kept, what has been sent to Anthropic, and
		how to take your data out or delete it. The last section says what the service stores and who processes it.
	</p>
</div>

{#if loading}
	<div class="stack"><div class="panel"><Status state="loading" lines={4} /></div></div>
{:else if controls}
	<div class="stack">
		<section class="panel" aria-labelledby="assistant-h">
			<h2 id="assistant-h">{t('privacy.assistant.heading')}</h2>
			{#if !auth.assistant}
				<p class="muted" role="status">{t('privacy.assistant.unavailable')}</p>
			{:else if enabled}
				<div class="switch-row">
					<p><strong>{t('privacy.assistant.on')}</strong> {t('privacy.assistant.onText')}</p>
					<button
						class="switch"
						type="button"
						role="switch"
						aria-checked="true"
						disabled={busy !== null}
						onclick={turnOff}
					>
						<span class="knob" aria-hidden="true"></span>
						<span class="switch-label">
							{busy === 'assistant' ? t('privacy.assistant.turningOff') : t('privacy.assistant.turnOff')}
						</span>
					</button>
				</div>
			{:else}
				<div class="switch-row">
					<p>
						<strong>{t('privacy.assistant.off')}</strong>
						{#if consentOutdated}
							{t('privacy.assistant.outdated')}
						{:else}
							{t('privacy.assistant.offText')}
						{/if}
					</p>
					<span class="knob off" aria-hidden="true"></span>
				</div>
				<ConsentPanel level={3} showPrivacyLink={false} onTurnedOn={loadActivity} />
			{/if}
		</section>

		{#if auth.assistant}
			<section class="panel" aria-labelledby="history-h">
				<h2 id="history-h">{t('privacy.history.heading')}</h2>
				<p>{t('privacy.history.intro')}</p>
				<fieldset class="options" disabled={busy !== null}>
					<legend>{t('privacy.history.legend')}</legend>
					{#each RETENTION_OPTIONS as option (option.value)}
						<label class="option">
							<input
								type="radio"
								name="retention"
								value={option.value}
								checked={retention === option.value}
								onchange={() => setRetention(option.value)}
							/>
							<span>
								<strong>{t(`privacy.retention.${option.value}.label`)}</strong>
								<span class="rule">{t(`privacy.retention.${option.value}.rule`)}</span>
							</span>
						</label>
					{/each}
				</fieldset>
				{#if sandbox}
					<p class="notice" role="note">{t('privacy.history.sandbox')}</p>
				{/if}
				<p class="small muted">{t('privacy.history.note')}</p>
			</section>
		{/if}

		<section class="panel" aria-labelledby="activity-h">
			<h2 id="activity-h">{t('privacy.activity.heading')}</h2>
			<p>
				{t('privacy.activity.intro')}
				{#if sandbox}
					{t('privacy.activity.sandbox')}
				{:else}
					{t('privacy.activity.kept')}
				{/if}
			</p>
			{#if !activityLoaded}
				<Status state="loading" lines={3} />
			{:else if items.length === 0 && !activityError}
				<p class="muted empty">{t('privacy.activity.empty')}</p>
			{:else if items.length > 0}
				<div class="table-scroll">
					<table class="ledger log" aria-label={t('privacy.activity.aria')}>
						<tbody>
							{#each items as item (item.id)}
								<tr>
									<td class="when"><time datetime={item.at}>{activityTime(item.at, formatLocale())}</time></td>
									<td>{item.description}</td>
								</tr>
							{/each}
						</tbody>
					</table>
				</div>
			{/if}
			{#if activityError}<p class="notice alert" role="alert">{activityError}</p>{/if}
			{#if next !== null}
				<div class="actions more">
					<button class="btn" type="button" disabled={loadingMore} onclick={showMore}>
						{loadingMore ? t('privacy.activity.loading') : t('privacy.activity.more')}
					</button>
				</div>
			{/if}
		</section>

		<h2 class="group" id="data-h">{t('privacy.data.heading')}</h2>
		<section class="panel" aria-labelledby="export-h">
			<h3 id="export-h">{t('privacy.export.heading')}</h3>
			<p>{t('privacy.export.text')}</p>
			<div class="actions">
				<button class="btn" type="button" disabled={busy !== null} onclick={download}>
					{busy === 'export' ? t('privacy.export.busy') : t('privacy.export.button')}
				</button>
			</div>
			{#if exported}<p class="notice ok" role="status">{t('privacy.export.done')}</p>{/if}
		</section>
		<DeleteAccount />

		{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	</div>
{:else if waitingForCode}
	{@const [before, after] = around('privacy.code.text')}
	<div class="stack">
		<p class="panel" role="status">{before}<a href="/">{t('privacy.code.link')}</a>{after}</p>
	</div>
{:else if signedIn}
	<div class="stack">
		<p class="panel alert" role="alert">{auth.loadError ?? t('privacy.account.unreadable')}</p>
	</div>
{:else}
	{@const [before, after] = around('privacy.signin.text')}
	<div class="stack">
		<p class="panel" role="status">
			{#if auth.available}
				{before}<a href="/login">{t('privacy.signin.link')}</a>{after}
			{:else}
				{t('privacy.signin.unavailable')}
			{/if}
		</p>
	</div>
{/if}

<div class="stack">
	<section class="panel statement" aria-labelledby="store-h">
		<h2 id="store-h">{t('privacy.store.heading')}</h2>
		<p>{t('privacy.store.intro')}</p>

		<h3>{t('privacy.stored.heading')}</h3>
		<ul>
			<li>{t('privacy.stored.1')}</li>
			<li>{t('privacy.stored.2')}</li>
			<li>{t('privacy.stored.3')}</li>
			<li>{t('privacy.stored.4')}</li>
			<li>{t('privacy.stored.5')}</li>
			<li>{t('privacy.stored.6')}</li>
			<li>{t('privacy.stored.7')}</li>
			<li>{t('privacy.stored.8')}</li>
		</ul>

		<h3>{t('privacy.sent.heading')}</h3>
		<ul>
			<li>{t('privacy.sent.1')}</li>
			<li>{t('privacy.sent.2')}</li>
			<li>{t('privacy.sent.3')}</li>
			<li>{t('privacy.sent.4')}</li>
			<li>{t('privacy.sent.5')}</li>
		</ul>

		<h3>{t('privacy.who.heading')}</h3>
		<ul>
			<li>{t('privacy.who.1')}</li>
			<li>{t('privacy.who.2')}</li>
			<li>{t('privacy.who.3')}</li>
			<li>{t('privacy.who.4')}</li>
		</ul>

		<h3>{t('privacy.backups.heading')}</h3>
		<ul>
			<li>{t('privacy.backups.1')}</li>
			<li>{t('privacy.backups.2')}</li>
			<li>{t('privacy.backups.3')}</li>
		</ul>
	</section>

	{#if !signedIn}<p><a href="/login">{t('privacy.backToSignIn')}</a></p>{/if}
</div>

<style>
	/* The page is a left-aligned stack of panels; running text keeps to a readable measure. */
	.stack {
		max-width: 48rem;
	}

	.stack > .panel > p,
	.stack > .panel > .small {
		margin-top: var(--space-2);
	}

	.stack > p.panel {
		max-width: none;
	}

	.panel.alert {
		border-color: var(--red);
		background: var(--red-wash);
	}

	.group {
		margin-top: var(--space-6);
	}

	.stack > .group + .panel {
		margin-top: var(--space-3);
	}

	.stack > .panel + .panel {
		margin-top: var(--space-5);
	}

	.stack + .stack {
		margin-top: var(--space-5);
	}

	/* A panel that holds one action is titled like the others. */
	#export-h {
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 600;
		line-height: 1.25;
	}

	/* A setting that is on or off: its state in words on the left, the switch on the right. */
	.switch-row {
		display: flex;
		flex-wrap: wrap;
		align-items: center;
		justify-content: space-between;
		gap: var(--space-3) var(--space-5);
	}

	.switch-row p {
		flex: 1 1 18rem;
	}

	.switch-row + :global(.consent) {
		margin-top: var(--space-5);
		padding-top: var(--space-5);
		border-top: var(--rule-width) solid var(--rule);
	}

	.switch {
		display: inline-flex;
		align-items: center;
		gap: var(--space-3);
		min-height: 2.75rem;
		padding: 0 var(--space-2);
		border: 0;
		border-radius: var(--radius-control);
		background: transparent;
		color: var(--ink);
		font: inherit;
		font-size: var(--step--1);
		font-weight: 600;
		cursor: pointer;
	}

	.switch:disabled {
		opacity: 0.55;
		cursor: default;
	}

	/* The knob is the switch's track and thumb in one: the thumb sits at the end of the track
	   while the setting is on and at the start while it is off. */
	.knob {
		position: relative;
		flex: none;
		width: 2.75rem;
		height: 1.5rem;
		border-radius: 999px;
		background: var(--accent);
		transition: background-color 150ms ease;
	}

	.knob::after {
		content: '';
		position: absolute;
		top: 3px;
		left: calc(100% - 1.5rem + 3px);
		width: calc(1.5rem - 6px);
		height: calc(1.5rem - 6px);
		border-radius: 50%;
		background: var(--on-accent);
		transition: left 150ms ease;
	}

	.knob.off {
		background: var(--rule-strong);
	}

	.knob.off::after {
		left: 3px;
	}

	/* Retention choices: one selectable row each; the chosen row takes the accent tint. */
	.options {
		display: grid;
		gap: var(--space-2);
		min-width: 0;
		margin: var(--space-4) 0 0;
		padding: 0;
		border: 0;
	}

	.options legend {
		margin-bottom: var(--space-2);
		padding: 0;
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
	}

	.option {
		display: grid;
		grid-template-columns: auto 1fr;
		align-items: start;
		gap: var(--space-3);
		padding: var(--space-3) var(--space-4);
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-control);
		cursor: pointer;
		transition:
			background-color 120ms ease,
			border-color 120ms ease;
	}

	.option:hover {
		border-color: var(--rule-strong);
	}

	.option:has(input:checked) {
		border-color: var(--accent);
		background: var(--accent-wash);
	}

	.option:has(input:focus-visible) {
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}

	.options:disabled .option {
		opacity: 0.7;
		cursor: default;
	}

	.option input {
		width: 1.1rem;
		height: 1.1rem;
		margin: 0.2em 0 0;
	}

	.option .rule {
		display: block;
		color: var(--ink-soft);
	}

	.stack > .panel > .notice,
	.stack > .panel > .actions {
		margin-top: var(--space-4);
	}

	/* The activity record: a quiet table of when and what, with no header band. */
	.log {
		margin-top: var(--space-2);
		font-size: var(--step--1);
	}

	.log td {
		overflow-wrap: anywhere;
	}

	.log .when {
		width: 11rem;
		color: var(--ink-soft);
		white-space: nowrap;
	}

	.log tbody tr:last-child td {
		border-bottom: 0;
	}

	.empty {
		margin-top: var(--space-2);
	}

	.more {
		margin-top: var(--space-4);
	}

	/* The statement of what is stored and who processes it reads as running text. */
	.statement h3 {
		margin-top: var(--space-5);
		padding-top: var(--space-4);
		border-top: var(--rule-width) solid var(--rule);
		font-family: var(--font-display);
		font-size: var(--step-1);
		font-weight: 600;
	}

	.statement ul {
		display: grid;
		gap: var(--space-2);
		margin: var(--space-3) 0 0;
		padding-left: var(--space-5);
		max-width: var(--measure);
	}

	@media (max-width: 36rem) {
		.log,
		.log tbody,
		.log tr,
		.log td {
			display: block;
		}

		.log .when {
			width: auto;
			padding-bottom: 0;
			border-bottom: 0;
		}

		.log td:not(.when) {
			padding-top: var(--space-1);
		}
	}
</style>
