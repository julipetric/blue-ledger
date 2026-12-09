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
	<title>Privacy &amp; data | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Privacy &amp; data</h1>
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
			<h2 id="assistant-h">Assistant</h2>
			{#if !auth.assistant}
				<p class="notice" role="status">The assistant is not available on this server.</p>
			{:else if enabled}
				<div class="card stack">
					<p><strong>On.</strong> The assistant sends your messages and the data it reads to Anthropic to answer.</p>
					<div class="actions">
						<button class="btn" type="button" disabled={busy !== null} onclick={turnOff}>
							{busy === 'assistant' ? 'Turning off…' : 'Turn off the assistant'}
						</button>
					</div>
				</div>
			{:else}
				<p>
					<strong>Off.</strong>
					{#if consentOutdated}
						The text below changed since you turned the assistant on, so it stays off until you agree to it again.
					{:else}
						While it is off, no request carries your data to Anthropic. The dashboard and the journal work without it.
					{/if}
				</p>
				<ConsentPanel level={3} showPrivacyLink={false} onTurnedOn={loadActivity} />
			{/if}
		</section>

		{#if auth.assistant}
			<section class="section" aria-labelledby="history-h">
				<h2 id="history-h">Chat history</h2>
				<p>How long a conversation with the assistant is kept after its last message.</p>
				<fieldset class="card options" disabled={busy !== null}>
					<legend>Keep conversations</legend>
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
								<strong>{option.label}</strong>
								<span class="rule">{option.rule}</span>
							</span>
						</label>
					{/each}
				</fieldset>
				{#if sandbox}
					<p class="notice" role="note">
						This is a sandbox. Whatever the setting, everything in it, conversations included, is deleted 7 days after you
						last use it.
					</p>
				{/if}
				<p class="small muted">
					A change applies to conversations saved from then on; a conversation already stored keeps its expiry until it is
					next saved. Expired conversations are removed by a job that runs every hour. Your export includes the
					conversations that are stored.
				</p>
			</section>
		{/if}

		<section class="section" aria-labelledby="activity-h">
			<h2 id="activity-h">Activity</h2>
			<p>
				What happened to your account, newest first. Each request to Anthropic is listed with the kinds of data it carried.
				Entries name kinds of data, never values.
				{#if sandbox}
					The record is deleted with the sandbox, 7 days after you last use it.
				{:else}
					The record is kept until you delete the account.
				{/if}
			</p>
			{#if !activityLoaded}
				<Status state="loading" lines={3} />
			{:else if items.length === 0 && !activityError}
				<p class="muted">Nothing has been recorded yet.</p>
			{:else}
				<ol class="log" aria-label="Activity, newest first">
					{#each items as item (item.id)}
						<li>
							<time datetime={item.at}>{activityTime(item.at)}</time>
							<span>{item.description}</span>
						</li>
					{/each}
				</ol>
			{/if}
			{#if activityError}<p class="notice alert" role="alert">{activityError}</p>{/if}
			{#if next !== null}
				<div class="actions more">
					<button class="btn" type="button" disabled={loadingMore} onclick={showMore}>
						{loadingMore ? 'Loading…' : 'Show more'}
					</button>
				</div>
			{/if}
		</section>

		<section class="section" aria-labelledby="data-h">
			<h2 id="data-h">Your data</h2>
			<div class="card stack">
				<h3>Export</h3>
				<p>
					Downloads one JSON file with your journal, settings, preferences, stored conversations and activity record. It
					does not include your email address, which the sign-in provider holds. Exporting is added to the activity
					record.
				</p>
				<div class="actions">
					<button class="btn" type="button" disabled={busy !== null} onclick={download}>
						{busy === 'export' ? 'Preparing…' : 'Export my data'}
					</button>
				</div>
				{#if exported}<p class="notice ok" role="status">Your export was downloaded.</p>{/if}
			</div>
			<DeleteAccount />
		</section>

		{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	</div>
{:else if waitingForCode}
	<p class="notice section" role="status">
		Enter the code from your authenticator app to manage the assistant and your data. <a href="/">Go to the dashboard</a>
		to be asked for it.
	</p>
{:else if signedIn}
	<p class="notice alert section" role="alert">
		{auth.loadError ?? 'Your account could not be read. Reload the page to try again.'}
	</p>
{:else}
	<p class="notice section" role="status">
		{#if auth.available}
			<a href="/login">Sign in or open a sandbox</a> to manage the assistant, chat history, activity and your data.
		{:else}
			Accounts are not available here, so there are no assistant, chat history or data controls on this page.
		{/if}
	</p>
{/if}

<div class="prose">
	<section class="section" aria-labelledby="store-h">
		<h2 id="store-h">What we store and who processes it</h2>
		<p>
			This describes the signed-in service. The public demo has no account and uses fictional data.
		</p>

		<h3>What is stored</h3>
		<ul>
			<li>
				Your journal, settings, conversations and the entries the assistant proposed are encrypted at rest. Each value is
				encrypted on its own (AES-256-GCM) with a key made for your account, and that key is itself encrypted with a master
				key that the service keeps in its environment, outside the database.
			</li>
			<li>
				The service holds those keys. It decrypts your data to compute views, check entries and run the assistant, so
				encryption at rest protects copies of the database, not your data from the service itself.
			</li>
			<li>
				Conversations hold your messages, the assistant's replies and the data it read to answer you.
			</li>
			<li>
				Not encrypted this way: your preferences (assistant on or off, chat history setting, which consent text you
				agreed to and when, when the account was last used), the activity record, which names kinds of data and never
				values, and the bookkeeping around your data: timestamps, identifiers and status fields such as the book's
				version and kind, when a conversation expires and the state of an entry the assistant proposed: pending,
				recorded, discarded or conflict.
			</li>
			<li>
				Your email address and sign-in credentials are held by the sign-in provider (Supabase).
			</li>
			<li>
				Vercel's request logs may hold the network addresses requests come from.
			</li>
			<li>
				A sandbox, the temporary account opened without signing up, is deleted with everything in it after 7 days
				without use.
			</li>
			<li>
				Short-lived counters for rate limits, daily question limits and sandbox creation are kept in Redis (Upstash) under
				your account identifier or network address. They hold no portfolio data.
			</li>
		</ul>

		<h3>What reaches Anthropic</h3>
		<ul>
			<li>
				With the assistant off, no request carries your data to Anthropic.
			</li>
			<li>
				With it on, each message is first checked by a smaller model (Claude Haiku) that decides whether it is about
				your portfolio. This check is also made at Anthropic. It receives the message and, as context, the assistant's
				previous reply. A message that cannot be checked is not passed on.
			</li>
			<li>
				A message that passes goes to the assistant, a Claude model at Anthropic, with the conversation so far and the data
				it asks for with its tools. The activity list above shows, for each request, the kinds of data it carried.
			</li>
			<li>
				Never sent: your email address, your password and sign-in tokens, your account identifier, and your journal or
				settings as files. The assistant receives only what its tools return when it asks.
			</li>
			<li>
				Anthropic processes what it receives under its commercial API terms. This service has not arranged zero data
				retention with it, so how long Anthropic keeps it follows those terms.
			</li>
		</ul>

		<h3>Who processes it</h3>
		<ul>
			<li>Vercel runs the website and the server.</li>
			<li>Supabase provides the database and sign-in.</li>
			<li>Upstash provides Redis.</li>
			<li>Anthropic answers the assistant's requests and the message check.</li>
		</ul>

		<h3>Backups, deletion and keys</h3>
		<ul>
			<li>
				The database provider keeps backups for its own retention window. Data you delete here can remain in backups
				taken earlier until they expire.
			</li>
			<li>
				Deleting the account removes its rows in the database, its keys in Redis and the sign-in account, right away.
			</li>
			<li>
				The master key is held by the service. If it were lost, the encrypted data could not be opened and would be lost.
				Export your data if you want a copy that does not depend on the service.
			</li>
		</ul>
	</section>

	{#if !signedIn}<p><a href="/login">Back to sign in</a></p>{/if}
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
