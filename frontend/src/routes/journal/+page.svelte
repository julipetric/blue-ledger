<script>
	// Journal: the transactions of the account's book, newest first, and a panel to add
	// entries. The book is read and written through the server. Entries are beancount text;
	// "Check" validates a draft against the whole book and shows what it does in plain language,
	// and the card that appears records it only when it validates, so the book never holds an
	// unbalanced entry. A record names the book version the check was made against: when the
	// book changed meanwhile it is refused and the entry has to be checked again.
	// Funding model: instrument buys and sells settle against Equity:Funding:<Broker>; cash
	// accounts are used only for FX, funds and dividends.
	import { onMount } from 'svelte';
	import { t, tm } from '$lib/i18n.svelte.js';
	import { auth, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import {
		account,
		ApiError,
		transactions as listTransactions,
		loadSettings,
		checkDraft,
		recordDraft,
		refresh,
		messagesOf
	} from '$lib/account.svelte.js';
	import ConfirmCard from '$lib/components/ConfirmCard.svelte';
	import Status from '$lib/components/Status.svelte';
	import { groupPostings, realizedKind } from '$lib/journalView.js';

	const PAGE = 50;

	// The calendar date where the person is: entries are dated by the day they are written, and
	// the UTC date is already tomorrow in the evening west of Greenwich.
	const today = () => new Date().toLocaleDateString('en-CA');

	// Each template is a starting point to edit: names and amounts are examples.
	// `label` is a message key; `text` is beancount and stays as written.
	const TEMPLATES = [
		{
			id: 'contribution',
			label: 'journal.template.contribution',
			text: () => `${today()} * "Contribution: Alpha settlement" ^contribution
  Equity:Funding:Alpha                     500.00 USD
  Income:Contributions
`
		},
		{
			id: 'buy',
			label: 'journal.template.buy',
			text: () => `${today()} * "Buy WRLD on Alpha" ^buy
  Assets:Broker:Alpha:WRLD                 10 WRLD {107.08 USD}
  Equity:Funding:Alpha
`
		},
		{
			id: 'sell',
			label: 'journal.template.sell',
			text: () => `${today()} * "Sell WRLD on Alpha" ^sell
  Assets:Broker:Alpha:WRLD                 -4 WRLD {} @ 109.01 USD
  Equity:Funding:Alpha                     436.04 USD
  Income:Capital-Gains
`
		},
		{
			id: 'dividend',
			label: 'journal.template.dividend',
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
	let check = $state(null); // {ok: false, errors} or {ok: true, entry, summary} of the last Check
	let recorded = $state(null);
	let recordErrors = $state([]);

	const fetchPage = (before) => listTransactions({ limit: PAGE, before, account: applied || null });

	async function reload() {
		loading = true;
		loadError = null;
		try {
			const page = await fetchPage(null);
			items = page.items;
			next = page.next;
		} catch (e) {
			loadError = messagesOf(e);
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
			loadError = messagesOf(e);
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
		ready = true;
		if (!isSignedIn() || !account.book) return;
		reload();
		try {
			accounts = (await loadSettings()).choices.accounts;
		} catch {
			// The filter still accepts typed prefixes without the suggestions.
		}
	});

	function useTemplate(template) {
		text = template.text();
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
			const checked = await checkDraft(text);
			check = checked.errors.length === 0 ? { ok: true, entry: checked.entry, summary: checked.summary } : { ok: false, errors: checked.errors };
		} catch (e) {
			check = { ok: false, errors: messagesOf(e) };
		} finally {
			busy = null;
		}
	}

	async function record() {
		busy = 'record';
		recorded = null;
		recordErrors = [];
		try {
			await recordDraft(text);
			check = null;
			recorded = true;
			text = '';
			await reload();
		} catch (e) {
			recordErrors = messagesOf(e);
			// A conflict means another session wrote first. The book's version is read again so
			// that the next check and record are made against it; nothing is checked for the person.
			if (e instanceof ApiError && e.status === 409) {
				check = null;
				await refresh().catch(() => {});
				await reload();
			}
		} finally {
			busy = null;
		}
	}

	const units = (p) => (p.units == null ? '' : `${p.units} ${p.currency ?? ''}`.trim());
	const cost = (p) =>
		p.cost == null ? '' : `{${p.cost} ${p.cost_currency ?? ''}${p.cost_date ? `, ${p.cost_date}` : ''}}`;
	const price = (p) => (p.price == null ? '' : `@ ${p.price} ${p.price_currency ?? ''}`.trim());
	const groupUnits = (g) => `${g.units} ${g.currency ?? ''}`.trim();
	const groupPrice = (g) => price({ price: g.price, price_currency: g.price_currency });

	// Expanded lot groups, keyed by transaction id and the group's position in its postings.
	let open = $state({});
	const toggle = (key) => (open[key] = !open[key]);
</script>

<svelte:head>
	<title>{t('journal.title')} | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>{t('journal.heading')}</h1>
	<p>{t('journal.intro')}</p>
</div>

{#if !ready}
	<Status state="loading" lines={5} />
{:else if !isSignedIn()}
	<p class="notice section" role="status">
		{t('journal.signedOut')}
		{#if auth.available}<a href="/login">{t('journal.signIn.link')}</a> {t('journal.signIn.after')}{/if}
	</p>
{:else if !account.book}
	<p class="notice section" role="status">{t('journal.noBook')}</p>
{:else}
	<section class="section" aria-labelledby="add-h">
		<h2 id="add-h">{t('journal.add.heading')}</h2>
		<p>{t('journal.add.intro')}</p>
		<div class="card add">
			<div class="actions" role="group" aria-label={t('journal.templates')}>
				<span class="muted small">{t('journal.startFrom')}</span>
				{#each TEMPLATES as template (template.id)}
					<button class="btn small" type="button" onclick={() => useTemplate(template)}>{t(template.label)}</button>
				{/each}
			</div>
			<div class="field">
				<label for="entries">{t('journal.entries')}</label>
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
					{t('journal.entries.help', {
						funding: 'Equity:Funding:<Broker>',
						lots: '{}',
						gains: 'Income:Capital-Gains'
					})}
				</p>
			</div>
			<div class="actions">
				<button class="btn primary" type="button" disabled={busy !== null || !text.trim()} onclick={preview}>
					{busy === 'check' ? t('journal.checking') : t('journal.check')}
				</button>
			</div>
			{#if check?.ok}
				<ConfirmCard
					entry={check.entry}
					summary={check.summary}
					busy={busy !== null}
					onDecide={(accept) => (accept ? record() : (check = null))}
				/>
			{:else if check}
				<div class="notice alert" role="alert">
					<p>{t('journal.check.problems')}</p>
					<ul>{#each check.errors as m}<li>{tm(m)}</li>{/each}</ul>
				</div>
			{/if}
			{#if recordErrors.length > 0}
				<div class="notice alert" role="alert">
					<p>{t('journal.record.failed')}</p>
					<ul>{#each recordErrors as m}<li>{tm(m)}</li>{/each}</ul>
				</div>
			{/if}
			{#if recorded}
				<p class="notice ok" role="status">{t('journal.recorded')}</p>
			{/if}
		</div>
	</section>

	<section class="section" aria-labelledby="list-h">
		<header>
			<div>
				<h2 id="list-h">{t('journal.transactions')}</h2>
			</div>
			<form
				class="filter"
				onsubmit={(e) => {
					e.preventDefault();
					applyFilter();
				}}
			>
				<div class="field">
					<label for="account-filter">{t('journal.filter.label')}</label>
					<input id="account-filter" type="text" list="account-options" placeholder={t('journal.filter.placeholder')} bind:value={filter} />
					<datalist id="account-options">
						{#each accounts as a (a)}<option value={a}></option>{/each}
					</datalist>
				</div>
				<button class="btn small" type="submit">{t('journal.filter.apply')}</button>
				{#if applied}<button class="btn small" type="button" onclick={clearFilter}>{t('journal.filter.clear')}</button>{/if}
			</form>
		</header>

		{#if loadError}
			<p class="notice alert" role="alert">{loadError.map(tm).join(' ')}</p>
		{/if}
		{#if loading && items.length === 0}
			<Status state="loading" lines={5} />
		{:else if items.length === 0 && !loadError}
			<Status state="empty" message={applied ? t('journal.empty.filtered', { prefix: applied }) : t('journal.empty')} />
		{:else}
			<ol class="txns">
				{#each items as txn (txn.id)}
					<li class="card">
						<div class="head">
							<time datetime={txn.date}>{txn.date}</time>
							<span class="flag" title={txn.flag === '!' ? t('journal.flag.pending') : t('journal.flag.cleared')}>{txn.flag}</span>
							<strong>{[txn.payee, txn.narration].filter(Boolean).join(' · ') || t('journal.untitled')}</strong>
							{#each txn.tags ?? [] as tag}<span class="tag">{tag}</span>{/each}
						</div>
						<div class="table-scroll">
							<table class="ledger">
								<caption class="sr">{t('journal.postings.caption', { date: txn.date })}</caption>
								<thead>
									<tr><th scope="col">{t('journal.col.account')}</th><th scope="col" class="num">{t('journal.col.amount')}</th><th scope="col">{t('journal.col.costPrice')}</th></tr>
								</thead>
								{#each groupPostings(txn.postings) as row, i (i)}
									{#if row.kind === 'group'}
										{@const key = `${txn.id}:${i}`}
										<tbody>
											<tr class="group">
												<td>
													<button class="disclosure" type="button" aria-expanded={!!open[key]} aria-controls={`lots-${key}`} onclick={() => toggle(key)}>
														<span class="chevron" aria-hidden="true">{open[key] ? '▾' : '▸'}</span>
														{row.account}
													</button>
												</td>
												<td class="num" class:neg={row.units.startsWith('-')}>{groupUnits(row)}</td>
												<td class="muted">{[t('journal.lots', { count: row.count }), groupPrice(row)].filter(Boolean).join(' ')}</td>
											</tr>
										</tbody>
										{#if open[key]}
											<tbody id={`lots-${key}`} class="lots">
												{#each row.lots as p}
													<tr>
														<td class="lot-account">{p.account}</td>
														<td class="num" class:neg={String(p.units ?? '').startsWith('-')}>{units(p)}</td>
														<td class="muted">{[cost(p), price(p)].filter(Boolean).join(' ')}</td>
													</tr>
												{/each}
											</tbody>
										{/if}
									{:else}
										{@const p = row.posting}
										{@const kind = realizedKind(p)}
										<tbody>
											<tr>
												<td>{p.account}</td>
												<td class="num" class:neg={String(p.units ?? '').startsWith('-')}>
													{#if kind}<span class={['realized', kind === 'gain' ? 'pos' : 'neg']}>{t(kind === 'gain' ? 'journal.gain.realized' : 'journal.gain.loss')}</span>{/if}
													{units(p)}
												</td>
												<td class="muted">{[cost(p), price(p)].filter(Boolean).join(' ')}</td>
											</tr>
										</tbody>
									{/if}
								{/each}
							</table>
						</div>
					</li>
				{/each}
			</ol>
			{#if next != null}
				<div class="more">
					<button class="btn" type="button" disabled={loading} onclick={more}>
						{loading ? t('journal.loading') : t('journal.older')}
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

	.disclosure {
		display: inline-flex;
		align-items: baseline;
		gap: var(--space-2);
		padding: 0;
		border: 0;
		background: none;
		color: inherit;
		font: inherit;
		text-align: left;
		cursor: pointer;
	}

	.disclosure:focus-visible {
		outline: 2px solid currentColor;
		outline-offset: 2px;
	}

	.chevron {
		width: 1em;
	}

	.lot-account {
		padding-left: 1.5rem;
		color: var(--ink-soft);
	}

	.realized {
		margin-right: var(--space-2);
		font-size: var(--step--1);
	}

	.more {
		margin-top: var(--space-4);
	}
</style>
