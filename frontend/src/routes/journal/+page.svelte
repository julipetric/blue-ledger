<script>
	// Journal: the transactions of the signed-in person's book, newest first, and a panel to
	// add entries. Entries are beancount text; "Check" validates a draft against the whole book
	// and "Record" stores it only when it validates, so the book never holds an unbalanced entry.
	// Funding model: instrument buys and sells settle against Equity:Funding:<Broker>; cash
	// accounts are used only for FX, funds and dividends.
	import { onMount } from 'svelte';
	import { goto } from '$app/navigation';
	import { account, auth, authJson, initAuth, isSignedIn, loadAccount } from '$lib/auth.svelte.js';
	import { loadAccountSettings } from '$lib/settings.svelte.js';
	import { invalidateViews } from '$lib/revision.svelte.js';
	import Status from '$lib/components/Status.svelte';

	const PAGE = 50;

	// The calendar date where the person is: entries are dated by the day they are written, and
	// the UTC date is already tomorrow in the evening west of Greenwich.
	const today = () => new Date().toLocaleDateString('en-CA');

	// Each template is a starting point to edit: names and amounts are examples.
	const TEMPLATES = [
		{
			id: 'contribution',
			label: 'Contribution',
			text: () => `${today()} * "Contribution: Alpha settlement" ^contribution
  Equity:Funding:Alpha                     500.00 USD
  Income:Contributions
`
		},
		{
			id: 'buy',
			label: 'Buy',
			text: () => `${today()} * "Buy WRLD on Alpha" ^buy
  Assets:Broker:Alpha:WRLD                 10 WRLD {107.08 USD}
  Equity:Funding:Alpha
`
		},
		{
			id: 'sell',
			label: 'Sell (FIFO)',
			text: () => `${today()} * "Sell WRLD on Alpha" ^sell
  Assets:Broker:Alpha:WRLD                 -4 WRLD {} @ 109.01 USD
  Equity:Funding:Alpha                     436.04 USD
  Income:Capital-Gains
`
		},
		{
			id: 'dividend',
			label: 'Dividend',
			text: () => `${today()} * "Dividend WRLD on Alpha" ^dividend
  Assets:Broker:Alpha:Cash:USD             3.20 USD
  Income:Dividends
`
		}
	];

	let ready = $state(false);
	let items = $state([]);
	let next = $state(null);
	let filter = $state('');
	let applied = $state('');
	let accounts = $state([]);
	let loading = $state(false);
	let loadError = $state(null);

	let text = $state('');
	let busy = $state(null);
	let check = $state(null); // {ok, errors} of the last Check
	let recorded = $state(null);
	let recordErrors = $state([]);

	async function fetchPage(before) {
		const params = new URLSearchParams({ limit: String(PAGE) });
		if (before != null) params.set('before', String(before));
		if (applied) params.set('account', applied);
		return authJson(`/api/me/transactions?${params}`);
	}

	async function reload() {
		loading = true;
		loadError = null;
		try {
			const page = await fetchPage(null);
			items = page.items;
			next = page.next;
		} catch (e) {
			loadError = e.message;
		} finally {
			loading = false;
		}
	}

	async function more() {
		loading = true;
		loadError = null;
		try {
			const page = await fetchPage(next);
			items = [...items, ...page.items];
			next = page.next;
		} catch (e) {
			loadError = e.message;
		} finally {
			loading = false;
		}
	}

	function applyFilter() {
		applied = filter.trim();
		reload();
	}

	function clearFilter() {
		filter = '';
		applyFilter();
	}

	onMount(async () => {
		await initAuth();
		if (isSignedIn()) await loadAccount();
		ready = true;
		if (!isSignedIn() || !account.book) return;
		reload();
		try {
			accounts = (await loadAccountSettings()).choices.accounts;
		} catch {
			// The filter still accepts typed prefixes without the suggestions.
		}
	});

	function useTemplate(t) {
		text = t.text();
		check = null;
		recorded = null;
		recordErrors = [];
	}

	function edited() {
		check = null;
		recorded = null;
		recordErrors = [];
	}

	async function preview() {
		busy = 'check';
		recorded = null;
		recordErrors = [];
		try {
			check = await authJson('/api/me/transactions/preview', { method: 'POST', json: { text } });
		} catch (e) {
			check = { ok: false, errors: e.messages ?? [e.message] };
		} finally {
			busy = null;
		}
	}

	async function record() {
		busy = 'record';
		check = null;
		recorded = null;
		recordErrors = [];
		try {
			const result = await authJson('/api/me/transactions', { method: 'POST', json: { text } });
			recorded = result.ids?.length ?? 0;
			text = '';
			invalidateViews();
			await reload();
		} catch (e) {
			recordErrors = e.messages ?? [e.message];
		} finally {
			busy = null;
		}
	}

	const units = (p) => (p.units == null ? '' : `${p.units} ${p.currency ?? ''}`.trim());
	const cost = (p) =>
		p.cost == null ? '' : `{${p.cost} ${p.cost_currency ?? ''}${p.cost_date ? `, ${p.cost_date}` : ''}}`;
	const price = (p) => (p.price == null ? '' : `@ ${p.price} ${p.price_currency ?? ''}`.trim());
</script>

<svelte:head>
	<title>Journal | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Journal</h1>
	<p>Every transaction in your portfolio, newest first, and a place to add more.</p>
</div>

{#if !ready}
	<Status state="loading" lines={5} />
{:else if !isSignedIn()}
	<p class="notice section" role="status">
		The journal belongs to your own portfolio.
		{#if auth.available}<a href="/login">Sign in</a> to see it.{:else}Accounts are not available on this server.{/if}
	</p>
{:else if !account.book}
	<p class="notice section" role="status">Set up your portfolio first, then its journal appears here.</p>
{:else}
	<section class="section" aria-labelledby="add-h">
		<h2 id="add-h">Add entries</h2>
		<p>Write beancount entries or start from a template. Check them first; Record stores them only if they balance.</p>
		<div class="card add">
			<div class="actions" role="group" aria-label="Templates">
				<span class="muted small">Start from</span>
				{#each TEMPLATES as t (t.id)}
					<button class="btn small" type="button" onclick={() => useTemplate(t)}>{t.label}</button>
				{/each}
			</div>
			<div class="field">
				<label for="entries">Entries</label>
				<textarea
					id="entries"
					rows="9"
					spellcheck="false"
					autocapitalize="off"
					bind:value={text}
					oninput={edited}
					aria-describedby="entries-help"
				></textarea>
				<p id="entries-help" class="muted small">
					Buys and sells settle against Equity:Funding:&lt;Broker&gt;. Sells use {'{}'} for FIFO lots and leave
					Income:Capital-Gains without an amount.
				</p>
			</div>
			<div class="actions">
				<button class="btn" type="button" disabled={busy !== null || !text.trim()} onclick={preview}>
					{busy === 'check' ? 'Checking…' : 'Check'}
				</button>
				<button class="btn primary" type="button" disabled={busy !== null || !text.trim()} onclick={record}>
					{busy === 'record' ? 'Recording…' : 'Record'}
				</button>
			</div>
			{#if check?.ok}
				<p class="notice ok" role="status">The entries are valid. Record them to add them to your journal.</p>
			{:else if check}
				<div class="notice alert" role="alert">
					<p>The entries have problems:</p>
					<ul>{#each check.errors as m}<li>{m}</li>{/each}</ul>
				</div>
			{/if}
			{#if recordErrors.length > 0}
				<div class="notice alert" role="alert">
					<p>Nothing was recorded:</p>
					<ul>{#each recordErrors as m}<li>{m}</li>{/each}</ul>
				</div>
			{/if}
			{#if recorded !== null}
				<p class="notice ok" role="status">
					Recorded {recorded} {recorded === 1 ? 'entry' : 'entries'}. The pages now show the updated portfolio.
				</p>
			{/if}
		</div>
	</section>

	<section class="section" aria-labelledby="list-h">
		<header>
			<div>
				<h2 id="list-h">Transactions</h2>
			</div>
			<form
				class="filter"
				onsubmit={(e) => {
					e.preventDefault();
					applyFilter();
				}}
			>
				<div class="field">
					<label for="account-filter">Account starts with</label>
					<input id="account-filter" type="text" list="account-options" placeholder="Assets:Broker:Alpha" bind:value={filter} />
					<datalist id="account-options">
						{#each accounts as a (a)}<option value={a}></option>{/each}
					</datalist>
				</div>
				<button class="btn small" type="submit">Filter</button>
				{#if applied}<button class="btn small" type="button" onclick={clearFilter}>Clear filter</button>{/if}
			</form>
		</header>

		{#if loadError}
			<p class="notice alert" role="alert">{loadError}</p>
		{/if}
		{#if loading && items.length === 0}
			<Status state="loading" lines={5} />
		{:else if items.length === 0 && !loadError}
			<Status state="empty" message={applied ? `No transactions on accounts starting with ${applied}.` : 'No transactions yet. Add your first entry above.'} />
		{:else}
			<ol class="txns">
				{#each items as t (t.id)}
					<li class="card">
						<div class="head">
							<time datetime={t.date}>{t.date}</time>
							<span class="flag" title={t.flag === '!' ? 'Pending' : 'Cleared'}>{t.flag}</span>
							<strong>{[t.payee, t.narration].filter(Boolean).join(' · ') || 'Untitled'}</strong>
							{#each t.tags ?? [] as tag}<span class="tag">{tag}</span>{/each}
						</div>
						<div class="table-scroll">
							<table class="ledger">
								<caption class="sr">Postings of the transaction on {t.date}</caption>
								<thead>
									<tr><th scope="col">Account</th><th scope="col" class="num">Amount</th><th scope="col">Cost and price</th></tr>
								</thead>
								<tbody>
									{#each t.postings as p}
										<tr>
											<td>{p.account}</td>
											<td class="num" class:neg={String(p.units ?? '').startsWith('-')}>{units(p)}</td>
											<td class="muted">{[cost(p), price(p)].filter(Boolean).join(' ')}</td>
										</tr>
									{/each}
								</tbody>
							</table>
						</div>
					</li>
				{/each}
			</ol>
			{#if next != null}
				<div class="more">
					<button class="btn" type="button" disabled={loading} onclick={more}>
						{loading ? 'Loading…' : 'Show older transactions'}
					</button>
				</div>
			{/if}
		{/if}
	</section>
{/if}

<style>
	.add {
		display: grid;
		gap: var(--space-4);
	}

	.filter {
		display: flex;
		flex-wrap: wrap;
		align-items: end;
		gap: var(--space-3);
	}

	.filter .field {
		min-width: 16rem;
	}

	.txns {
		display: grid;
		grid-template-columns: minmax(0, 1fr);
		gap: var(--space-3);
		margin: 0;
		padding: 0;
		list-style: none;
	}

	.txns .card {
		padding: var(--space-4);
	}

	.head {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--space-2) var(--space-3);
		margin-bottom: var(--space-2);
	}

	.head time {
		color: var(--ink-soft);
		font-family: var(--font-figure);
		font-size: var(--step--1);
	}

	.flag {
		color: var(--ink-soft);
	}

	.sr {
		position: absolute;
		width: 1px;
		height: 1px;
		overflow: hidden;
		clip-path: inset(50%);
	}

	.more {
		margin-top: var(--space-4);
	}
</style>
