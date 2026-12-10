<script>
	// Journal: the transactions of the account's book, newest first, and a panel to add
	// transactions. The book is read and written through the server. Each transaction is shown as
	// a plain-language headline with its accounting detail behind a disclosure. A new transaction
	// is written as ledger text; "Check" validates a draft against the whole book and shows what
	// it does in plain language, and the card that appears records it only when it validates, so
	// the book never holds an unbalanced entry. A record names the book version the check was made against: when the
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
	import LedgerArt from '$lib/components/art/LedgerArt.svelte';
	import { groupPostings, realizedKind, describeTransaction } from '$lib/journalView.js';
	import { describeAccount, brokersOf, brokerPrefix } from '$lib/accountLabel.js';

	const PAGE = 50;

	// The calendar date where the person is: entries are dated by the day they are written, and
	// the UTC date is already tomorrow in the evening west of Greenwich.
	const today = () => new Date().toLocaleDateString('en-CA');

	// Each template is a starting point to edit: names and amounts are examples.
	// `label` is a message key; `text` is ledger text and stays as written.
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
	let broker = $state('');
	let applied = $state('');
	let accounts = $state([]);
	let loading = $state(false);
	let loadError = $state(null);

	let text = $state('');
	let advancedOpen = $state(false);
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

	// Selecting a broker lists the transactions with a posting on any of its asset accounts.
	function applyFilter() {
		applied = broker ? brokerPrefix(broker) : '';
		reload();
	}

	// Brokers of the book's accounts, plus the broker being filtered on.
	const brokers = $derived(brokersOf([...accounts, ...(broker ? [brokerPrefix(broker)] : [])]));

	onMount(async () => {
		await initAuth();
		ready = true;
		if (!isSignedIn() || !account.book) return;
		reload();
		try {
			accounts = (await loadSettings()).choices.accounts;
		} catch {
			// The broker filter has no choices while the account list is unavailable.
		}
	});

	function useTemplate(template) {
		text = template.text();
		advancedOpen = true;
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
		p.cost == null
			? ''
			: t(p.cost_date ? 'journal.cost.dated' : 'journal.cost', {
					value: `${p.cost} ${p.cost_currency ?? ''}`.trim(),
					date: p.cost_date
				});
	const price = (p) => (p.price == null ? '' : t('journal.price', { value: `${p.price} ${p.price_currency ?? ''}`.trim() }));
	const label = (path) => {
		const d = describeAccount(path);
		return t(d.key, d.params);
	};
	const headline = (txn) => {
		const h = describeTransaction(txn.postings);
		return { ...h, title: t(`journal.headline.${h.kind}`, h.params) };
	};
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
	<div class="panel"><Status state="loading" lines={5} /></div>
{:else if !isSignedIn()}
	<section class="panel notice-panel" role="status">
		<p>
			{t('journal.signedOut')}
			{#if auth.available}<a href="/login">{t('journal.signIn.link')}</a> {t('journal.signIn.after')}{/if}
		</p>
	</section>
{:else if !account.book}
	<section class="panel notice-panel" role="status">
		<p>{t('journal.noBook')}</p>
	</section>
{:else}
	<section class="panel" aria-labelledby="add-h">
		<h2 id="add-h">{t('journal.add.heading')}</h2>
		<p>{t('journal.add.intro')}</p>
		<div class="add">
			<div class="actions" role="group" aria-label={t('journal.templates')}>
				<span class="muted small">{t('journal.startFrom')}</span>
				{#each TEMPLATES as template (template.id)}
					<button class="btn small" type="button" onclick={() => useTemplate(template)}>{t(template.label)}</button>
				{/each}
			</div>
			<details class="advanced" bind:open={advancedOpen}>
				<summary>{t('journal.advanced')}</summary>
				<div class="advanced-body">
					<p class="muted small">{t('journal.advanced.intro')}</p>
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
						<p id="entries-help" class="muted small">{t('journal.entries.help')}</p>
					</div>
					<div class="actions">
						<button class="btn primary" type="button" disabled={busy !== null || !text.trim()} onclick={preview}>
							{busy === 'check' ? t('journal.checking') : t('journal.check')}
						</button>
					</div>
				</div>
			</details>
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

	<section class="panel" aria-labelledby="list-h">
		<header>
			<h2 id="list-h">{t('journal.transactions')}</h2>
			<div class="filter">
				<div class="field">
					<label for="broker-filter">{t('journal.filter.label')}</label>
					<select id="broker-filter" bind:value={broker} onchange={applyFilter}>
						<option value="">{t('journal.filter.all')}</option>
						{#each brokers as b (b)}<option value={b}>{b}</option>{/each}
					</select>
				</div>
			</div>
		</header>

		{#if loadError}
			<p class="notice alert" role="alert">{loadError.map(tm).join(' ')}</p>
		{/if}
		{#if loading && items.length === 0}
			<Status state="loading" lines={5} />
		{:else if items.length === 0 && !loadError}
			<Status state="empty" art={applied ? null : LedgerArt} message={applied ? t('journal.empty.filtered', { broker }) : t('journal.empty')} />
		{:else}
			<ol class="txns">
				{#each items as txn (txn.id)}
					{@const h = headline(txn)}
					<li class="txn">
						<div class="head">
							<time datetime={txn.date}>{txn.date}</time>
							<div class="what">
								<p class="title">
									<strong>{h.kind === 'other' ? [txn.payee, txn.narration].filter(Boolean).join(' · ') || t('journal.untitled') : h.title}</strong>
									<span class="flag" title={txn.flag === '!' ? t('journal.flag.pending') : t('journal.flag.cleared')}>{txn.flag}</span>
									{#each txn.tags ?? [] as tag}<span class="tag">{tag}</span>{/each}
								</p>
								{#if h.kind !== 'other' && (txn.payee || txn.narration)}
									<p class="muted small note">{[txn.payee, txn.narration].filter(Boolean).join(' · ')}</p>
								{/if}
							</div>
							<div class="figure">
								{#if h.amount}<span class="headline-amount">{h.amount}</span>{/if}
								{#if h.realized}
									<span class={['realized', h.realized.kind === 'gain' ? 'pos' : 'neg']}>
										{t('journal.gain.amount', { kind: t(h.realized.kind === 'gain' ? 'journal.gain.realized' : 'journal.gain.loss'), amount: h.realized.amount })}
									</span>
								{/if}
							</div>
						</div>
						<details class="detail">
							<summary>{t('journal.detail.show')}</summary>
							<div class="table-scroll">
								<table class="ledger postings">
									<caption class="sr-only">{t('journal.postings.caption', { date: txn.date })}</caption>
									<thead>
										<tr><th scope="col">{t('journal.col.account')}</th><th scope="col" class="num">{t('journal.col.amount')}</th><th scope="col">{t('journal.col.costPrice')}</th></tr>
									</thead>
									{#each groupPostings(txn.postings) as row, i (i)}
										{#if row.kind === 'group'}
											{@const key = `${txn.id}:${i}`}
											<tbody>
												<tr class="group">
													<td>
														<button class="disclosure" type="button" aria-expanded={!!open[key]} aria-controls={`lots-${key}`} title={row.account} onclick={() => toggle(key)}>
															<span class="chevron" aria-hidden="true">{open[key] ? '▾' : '▸'}</span>
															{label(row.account)}
														</button>
													</td>
													<td class="num" class:neg={row.units.startsWith('-')}>{groupUnits(row)}</td>
													<td class="muted">{[t('journal.lots', { count: row.count }), groupPrice(row)].filter(Boolean).join(', ')}</td>
												</tr>
											</tbody>
											{#if open[key]}
												<tbody id={`lots-${key}`} class="lots">
													{#each row.lots as p}
														<tr>
															<td class="lot-account" title={p.account}>{label(p.account)}</td>
															<td class="num" class:neg={String(p.units ?? '').startsWith('-')}>{units(p)}</td>
															<td class="muted">{[cost(p), price(p)].filter(Boolean).join(', ')}</td>
														</tr>
													{/each}
												</tbody>
											{/if}
										{:else}
											{@const p = row.posting}
											{@const kind = realizedKind(p)}
											<tbody>
												<tr class={kind ? ['gain-row', kind === 'gain' ? 'gain' : 'loss'] : ''}>
													<td title={p.account}>{label(p.account)}</td>
													<td class="num" class:neg={String(p.units ?? '').startsWith('-')}>
														{#if kind}<span class={['realized', kind === 'gain' ? 'pos' : 'neg']}>{t(kind === 'gain' ? 'journal.gain.realized' : 'journal.gain.loss')}</span>{/if}
														{units(p)}
													</td>
													<td class="muted">{[cost(p), price(p)].filter(Boolean).join(', ')}</td>
												</tr>
											</tbody>
										{/if}
									{/each}
								</table>
							</div>
						</details>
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
	.notice-panel a {
		font-weight: 600;
	}

	.add {
		display: grid;
		gap: var(--space-4);
	}

	.filter .field {
		min-width: 12rem;
	}

	/* The text editor: a tile holding the ledger text in the monospace face, with a visible
	   focus ring on the field. */
	.advanced {
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-control);
		background: var(--band);
	}

	.advanced > summary,
	.detail > summary {
		cursor: pointer;
		color: var(--ink-soft);
		font-weight: 600;
	}

	.advanced > summary {
		padding: var(--space-3) var(--space-4);
	}

	.advanced > summary:hover,
	.detail > summary:hover {
		color: var(--ink);
	}

	.advanced-body {
		display: grid;
		gap: var(--space-3);
		padding: 0 var(--space-4) var(--space-4);
	}

	.advanced textarea {
		min-height: 12rem;
		padding: var(--space-3) var(--space-4);
		font-family: var(--font-figure);
		font-size: var(--step--1);
		line-height: 1.7;
		tab-size: 2;
	}

	.advanced textarea:focus-visible {
		border-color: var(--accent);
		outline: 2px solid var(--accent);
		outline-offset: 2px;
	}

	/* The ledger: entries are ruled lines, newest first. Each is a date, what happened with its
	   figures at the right, and the postings behind a disclosure. */
	.txns {
		margin: 0;
		padding: 0;
		list-style: none;
		border-top: var(--rule-width) solid var(--rule);
	}

	.txn {
		padding: var(--space-4) 0;
		border-bottom: var(--rule-width) solid var(--rule);
	}

	.head {
		display: grid;
		grid-template-columns: 6.5rem minmax(0, 1fr) auto;
		align-items: start;
		gap: var(--space-1) var(--space-4);
	}

	.head time {
		color: var(--ink-soft);
		font-family: var(--font-figure);
		font-size: var(--step--1);
		line-height: 1.7;
	}

	.what {
		display: grid;
		gap: var(--space-1);
		min-width: 0;
	}

	.title {
		display: flex;
		flex-wrap: wrap;
		align-items: baseline;
		gap: var(--space-1) var(--space-2);
		max-width: none;
	}

	.note {
		max-width: none;
	}

	.flag {
		color: var(--ink-soft);
		font-family: var(--font-figure);
		font-size: var(--step--1);
	}

	.figure {
		display: grid;
		justify-items: end;
		gap: var(--space-1);
		text-align: right;
	}

	.headline-amount {
		font-family: var(--font-figure);
		font-size: var(--step--1);
		font-weight: 600;
		line-height: 1.7;
		white-space: nowrap;
	}

	/* Realized gains and losses are worked out by the book, not entered: they carry a tinted
	   label so they read apart from the amounts that move. */
	.realized {
		display: inline-block;
		padding: 0 var(--space-2);
		border-radius: 999px;
		font-size: var(--step--1);
		font-weight: 600;
		line-height: 1.6;
	}

	.realized.pos {
		background: var(--green-wash);
	}

	.realized.neg {
		background: var(--red-wash);
	}

	.figure .realized {
		white-space: nowrap;
	}

	.detail {
		margin: var(--space-2) 0 0 calc(6.5rem + var(--space-4));
	}

	.detail[open] > summary {
		margin-bottom: var(--space-2);
	}

	.postings {
		min-width: 38rem;
	}

	.postings th:first-child,
	.postings td:first-child {
		min-width: 11rem;
	}

	.postings td.muted {
		min-width: 13rem;
	}

	/* Figures and cost lines are set in the monospace face; account names stay in the interface
	   face. */
	.postings td.num,
	.postings td.muted {
		font-family: var(--font-figure);
		font-size: var(--step--1);
	}

	.postings tr.gain-row > td {
		background: var(--band);
	}

	/* Capital-gains postings are booked with the opposite sign to the result, so the amount takes
	   the colour of the result it stands for. */
	.postings tr.gain > td:first-child {
		box-shadow: inset 3px 0 0 var(--green);
	}

	.postings tr.gain > td.num {
		color: var(--green);
	}

	.postings tr.loss > td:first-child {
		box-shadow: inset 3px 0 0 var(--red);
	}

	.postings tr.loss > td.num {
		color: var(--red);
	}

	.postings .realized {
		margin-right: var(--space-2);
		font-family: var(--font-ui);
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

	.chevron {
		width: 1em;
	}

	.lot-account {
		padding-left: 1.5rem;
		color: var(--ink-soft);
	}

	.more {
		margin-top: var(--space-4);
	}

	@media (max-width: 40rem) {
		.head {
			grid-template-columns: minmax(0, 1fr) auto;
		}

		.head time {
			grid-column: 1 / -1;
			line-height: 1.4;
		}

		.detail {
			margin-left: 0;
		}
	}
</style>
