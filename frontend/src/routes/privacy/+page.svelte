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
	<div class="section"><Status state="loading" lines={4} /></div>
{:else if controls}
	<div class="prose">
		<section class="section" aria-labelledby="assistant-h">
			<h2 id="assistant-h">{t('privacy.assistant.heading')}</h2>
			{#if !auth.assistant}
				<p class="notice" role="status">{t('privacy.assistant.unavailable')}</p>
			{:else if enabled}
				<div class="card stack">
					<p><strong>{t('privacy.assistant.on')}</strong> {t('privacy.assistant.onText')}</p>
					<div class="actions">
						<button class="btn" type="button" disabled={busy !== null} onclick={turnOff}>
							{busy === 'assistant' ? t('privacy.assistant.turningOff') : t('privacy.assistant.turnOff')}
						</button>
					</div>
				</div>
			{:else}
				<p>
					<strong>{t('privacy.assistant.off')}</strong>
					{#if consentOutdated}
						{t('privacy.assistant.outdated')}
					{:else}
						{t('privacy.assistant.offText')}
					{/if}
				</p>
				<ConsentPanel level={3} showPrivacyLink={false} onTurnedOn={loadActivity} />
			{/if}
		</section>

		{#if auth.assistant}
			<section class="section" aria-labelledby="history-h">
				<h2 id="history-h">{t('privacy.history.heading')}</h2>
				<p>{t('privacy.history.intro')}</p>
				<fieldset class="card options" disabled={busy !== null}>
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
					<p class="notice" role="note">
						{t('privacy.history.sandbox')}
					</p>
				{/if}
				<p class="small muted">
					{t('privacy.history.note')}
				</p>
			</section>
		{/if}

		<section class="section" aria-labelledby="activity-h">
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
				<p class="muted">{t('privacy.activity.empty')}</p>
			{:else}
				<ol class="log" aria-label={t('privacy.activity.aria')}>
					{#each items as item (item.id)}
						<li>
							<time datetime={item.at}>{activityTime(item.at, formatLocale())}</time>
							<span>{item.description}</span>
						</li>
					{/each}
				</ol>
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

		<section class="section" aria-labelledby="data-h">
			<h2 id="data-h">{t('privacy.data.heading')}</h2>
			<div class="card stack">
				<h3>{t('privacy.export.heading')}</h3>
				<p>
					{t('privacy.export.text')}
				</p>
				<div class="actions">
					<button class="btn" type="button" disabled={busy !== null} onclick={download}>
						{busy === 'export' ? t('privacy.export.busy') : t('privacy.export.button')}
					</button>
				</div>
				{#if exported}<p class="notice ok" role="status">{t('privacy.export.done')}</p>{/if}
			</div>
			<DeleteAccount />
		</section>

		{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	</div>
{:else if waitingForCode}
	{@const [before, after] = around('privacy.code.text')}
	<p class="notice section" role="status">
		{before}<a href="/">{t('privacy.code.link')}</a>{after}
	</p>
{:else if signedIn}
	<p class="notice alert section" role="alert">
		{auth.loadError ?? t('privacy.account.unreadable')}
	</p>
{:else}
	{@const [before, after] = around('privacy.signin.text')}
	<p class="notice section" role="status">
		{#if auth.available}
			{before}<a href="/login">{t('privacy.signin.link')}</a>{after}
		{:else}
			{t('privacy.signin.unavailable')}
		{/if}
	</p>
{/if}

<div class="prose">
	<section class="section" aria-labelledby="store-h">
		<h2 id="store-h">{t('privacy.store.heading')}</h2>
		<p>{t('privacy.store.intro')}</p>

		<h3>{t('privacy.stored.heading')}</h3>
		<ul>
			<li>
				{t('privacy.stored.1')}
			</li>
			<li>
				{t('privacy.stored.2')}
			</li>
			<li>
				{t('privacy.stored.3')}
			</li>
			<li>
				{t('privacy.stored.4')}
			</li>
			<li>
				{t('privacy.stored.5')}
			</li>
			<li>
				{t('privacy.stored.6')}
			</li>
			<li>
				{t('privacy.stored.7')}
			</li>
			<li>
				{t('privacy.stored.8')}
			</li>
		</ul>

		<h3>{t('privacy.sent.heading')}</h3>
		<ul>
			<li>
				{t('privacy.sent.1')}
			</li>
			<li>
				{t('privacy.sent.2')}
			</li>
			<li>
				{t('privacy.sent.3')}
			</li>
			<li>
				{t('privacy.sent.4')}
			</li>
			<li>
				{t('privacy.sent.5')}
			</li>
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
			<li>
				{t('privacy.backups.1')}
			</li>
			<li>
				{t('privacy.backups.2')}
			</li>
			<li>
				{t('privacy.backups.3')}
			</li>
		</ul>
	</section>

	{#if !signedIn}<p><a href="/login">{t('privacy.backToSignIn')}</a></p>{/if}
</div>

<style>
	.prose {
		max-width: 44rem;
	}

	.prose h3 {
		margin-top: var(--space-5);
		font-size: var(--step-0);
	}

	.prose ul {
		display: grid;
		gap: var(--space-2);
		margin: var(--space-2) 0 0;
		padding-left: var(--space-5);
	}

	.section > p + * {
		margin-top: var(--space-3);
	}

	.stack {
		display: grid;
		gap: var(--space-3);
		justify-items: start;
		margin-top: var(--space-3);
	}

	.options {
		display: grid;
		gap: var(--space-3);
		margin: var(--space-3) 0 0;
		min-width: 0;
	}

	.options legend {
		padding: 0 var(--space-2);
		font-size: var(--step--1);
		font-weight: 600;
		color: var(--ink-soft);
	}

	.option {
		display: grid;
		grid-template-columns: auto 1fr;
		align-items: start;
		gap: var(--space-3);
	}

	.option input {
		margin-top: 0.3em;
	}

	.option .rule {
		display: block;
		color: var(--ink-soft);
	}

	.log {
		margin: var(--space-3) 0 0;
		padding: 0;
		list-style: none;
		border-top: var(--rule-width) solid var(--rule);
	}

	.log li {
		display: grid;
		grid-template-columns: 11rem 1fr;
		gap: var(--space-1) var(--space-4);
		padding: var(--space-2) 0;
		border-bottom: var(--rule-width) solid var(--rule);
		overflow-wrap: anywhere;
	}

	.log time {
		color: var(--ink-soft);
		font-size: var(--step--1);
	}

	.more {
		margin-top: var(--space-3);
	}

	@media (max-width: 30rem) {
		.log li {
			grid-template-columns: 1fr;
		}
	}
</style>
