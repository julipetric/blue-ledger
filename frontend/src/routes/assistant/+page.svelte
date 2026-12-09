<script>
	// Assistant: a conversation about the signed-in portfolio. Replies stream in as plain text
	// (never as markup), one muted line says what the assistant read, and an entry it prepares
	// appears on a card that records it only when the person presses "Record". The assistant is
	// off until the person turns it on from the consent screen, which lists what is sent to
	// Anthropic to answer.
	import { onMount, tick, untrack } from 'svelte';
	import { auth, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import { account, savePreferences, messagesOf } from '$lib/account.svelte.js';
	import { chat, canAsk, ask, decide, stop, reset, consentGiven, adopt } from '$lib/assistant.svelte.js';
	import { ANSWER_FIRST, OUTCOMES } from '$lib/assistant.js';
	import ConfirmCard from '$lib/components/ConfirmCard.svelte';
	import Status from '$lib/components/Status.svelte';

	const EXAMPLES = [
		'How is my portfolio split across buckets, and is anything outside its range?',
		'How are my savings goals doing?',
		'Record a buy of 10 WRLD on Alpha at 107.08 USD today.'
	];

	// The server refuses a longer message (backend/guard.py, MAX_CHARS).
	const MAX_MESSAGE = 2000;

	let ready = $state(false);
	let draft = $state('');
	/** @type {HTMLElement | undefined} */
	let end = $state();
	/** @type {HTMLTextAreaElement | undefined} */
	let input = $state();
	let turningOn = $state(false);
	let consentError = $state('');

	onMount(async () => {
		await initAuth();
		ready = true;
	});

	// The conversation belongs to the account that is open.
	$effect(() => {
		const owner = account.user?.id ?? null;
		untrack(() => adopt(owner));
	});

	let sandbox = $derived(account.user?.sandbox === true);
	let hasBook = $derived(isSignedIn() && !!account.book);
	let consented = $derived(
		account.preferences?.assistant_enabled === true &&
			account.preferences?.consent_version === auth.consentVersion &&
			!chat.consentNeeded
	);
	let waiting = $derived(chat.items.some((i) => i.kind === 'card' && i.outcome === null));

	// A message the server refused for want of consent goes back into the composer.
	$effect(() => {
		const text = chat.returned;
		if (text === null) return;
		draft = text;
		chat.returned = null;
	});

	// Keep the newest line in view while a reply streams in.
	$effect(() => {
		chat.items.length;
		chat.items.at(-1)?.text;
		chat.busy;
		tick().then(() => end?.scrollIntoView({ block: 'end' }));
	});

	function send(text) {
		const value = text.trim();
		if (!value || !canAsk()) return;
		draft = '';
		ask(value);
	}

	function onKeydown(event) {
		if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
			event.preventDefault();
			send(draft);
		}
	}

	async function answer(record) {
		await decide(record);
		await tick();
		input?.focus();
	}

	async function turnOn() {
		turningOn = true;
		consentError = '';
		try {
			await savePreferences({ assistant_enabled: true, consent_version: auth.consentVersion });
			consentGiven();
		} catch (e) {
			consentError = messagesOf(e).join(' ');
		} finally {
			turningOn = false;
		}
	}
</script>

<svelte:head>
	<title>Assistant | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Assistant</h1>
	<p>Ask about the portfolio in plain language, or describe an operation and review the entry before it is recorded.</p>
</div>

{#if sandbox}
	<p class="notice banner" role="note">Sample portfolio. It is deleted 7 days after your last visit.</p>
{/if}

{#if !ready || (isSignedIn() && !account.ready && !auth.loadError)}
	<div class="section"><Status state="loading" lines={4} /></div>
{:else if !auth.assistant}
	<p class="notice section" role="status">The assistant is not available on this server.</p>
{:else if !isSignedIn()}
	<p class="notice section" role="status">
		The assistant works on your own portfolio.
		{#if auth.available}<a href="/login">Sign in or open a sandbox</a> to use it.{/if}
	</p>
{:else if auth.loadError}
	<p class="notice alert section" role="alert">{auth.loadError}</p>
{:else if !hasBook}
	<p class="notice section" role="status">Set up your portfolio first, then ask the assistant about it.</p>
{:else}
	{#if !consented}
		<section class="consent card" aria-labelledby="consent-h">
			<h2 id="consent-h">Turn on the assistant</h2>
			<p>
				To answer, the assistant sends your messages and the portfolio data it reads to Anthropic. These are the kinds of data
				that can be sent:
			</p>
			<ul aria-label="Data that can be sent">
				{#each auth.assistantCategories as label (label)}<li>{label}</li>{/each}
			</ul>
			<p><a href="/privacy">Privacy and data</a></p>
			{#if consentError}<p class="notice alert" role="alert">{consentError}</p>{/if}
			<div class="actions">
				<button class="btn primary" type="button" disabled={turningOn || auth.consentVersion === null} onclick={turnOn}>
					Turn on the assistant
				</button>
			</div>
		</section>
	{:else}
		<div class="thread" role="log" aria-live="polite" aria-label="Conversation">
			{#if chat.items.length === 0}
				<div class="examples">
					<p class="muted">Try one of these.</p>
					<ul>
						{#each EXAMPLES as example}
							<li>
								<button class="btn example" type="button" onclick={() => send(example)}>{example}</button>
							</li>
						{/each}
					</ul>
				</div>
			{/if}

			{#each chat.items as item (item.id)}
				{#if item.kind === 'user'}
					<div class="turn you"><span class="who">You</span><p>{item.text}</p></div>
				{:else if item.kind === 'assistant'}
					<div class="turn bot"><span class="who">Assistant</span><p>{item.text}</p></div>
				{:else if item.kind === 'activity'}
					<p class="activity">{item.text}</p>
				{:else if item.kind === 'card'}
					<ConfirmCard
						entry={item.entry}
						summary={item.summary}
						busy={item.sending}
						outcome={item.outcome === null ? null : OUTCOMES[item.outcome]}
						onDecide={answer}
					/>
				{:else if item.kind === 'error'}
					<p class="notice alert" role="alert">{item.text}</p>
				{/if}
			{/each}
			<div bind:this={end} class="end"></div>
		</div>

		<form
			class="composer"
			onsubmit={(e) => {
				e.preventDefault();
				send(draft);
			}}
		>
			<div class="field">
				<label for="message">Message</label>
				<textarea
					id="message"
					rows="2"
					maxlength={MAX_MESSAGE}
					bind:this={input}
					bind:value={draft}
					onkeydown={onKeydown}
					disabled={waiting}
					placeholder={waiting ? ANSWER_FIRST : 'Ask a question or describe an operation'}
					spellcheck="true"
				></textarea>
			</div>
			<div class="actions">
				{#if chat.busy}
					<button class="btn" type="button" onclick={stop}>Stop</button>
				{:else}
					<button class="btn primary" type="submit" disabled={waiting || !draft.trim()}>Send</button>
				{/if}
				{#if chat.items.length > 0}
					<button class="btn small" type="button" onclick={reset}>New conversation</button>
				{/if}
			</div>
		</form>
	{/if}
{/if}

<style>
	.banner {
		margin-top: var(--space-5);
		max-width: var(--measure);
		background: var(--banner);
		border-left-color: var(--amber);
		color: var(--banner-ink);
		font-size: var(--step--1);
	}

	.consent {
		display: grid;
		gap: var(--space-3);
		max-width: 40rem;
		margin-top: var(--space-5);
		padding: var(--space-4) var(--space-5);
	}

	.consent ul {
		display: grid;
		gap: var(--space-1);
		margin: 0;
		padding-left: var(--space-5);
		color: var(--ink-soft);
	}

	.thread {
		display: grid;
		gap: var(--space-4);
		max-width: 52rem;
		margin-top: var(--space-5);
		padding-bottom: var(--space-4);
	}

	.examples ul {
		display: grid;
		gap: var(--space-2);
		margin: var(--space-2) 0 0;
		padding: 0;
		list-style: none;
	}

	.example {
		width: 100%;
		justify-content: flex-start;
		font-weight: 500;
		text-align: left;
	}

	.turn {
		display: grid;
		gap: var(--space-1);
		padding: var(--space-3) var(--space-4);
		border-left: 3px solid var(--rule-strong);
	}

	.turn.you {
		background: var(--sheet);
		border: var(--rule-width) solid var(--rule);
		border-left: 3px solid var(--rule-strong);
		border-radius: var(--radius);
	}

	.turn.bot {
		border-left-color: var(--accent);
	}

	.who {
		color: var(--ink-soft);
		font-size: var(--step--1);
		font-weight: 600;
	}

	/* Replies are text, not markup: line breaks the model wrote are kept and nothing else is
	   interpreted. Long words wrap instead of widening the page. */
	.turn p {
		max-width: none;
		white-space: pre-wrap;
		overflow-wrap: anywhere;
	}

	.activity {
		margin: 0;
		color: var(--ink-soft);
		font-family: var(--font-figure);
		font-size: var(--step--1);
	}

	/* The composer covers the foot of the window; scrolling to the newest line leaves room for it. */
	.end {
		height: 1px;
		scroll-margin-bottom: 12rem;
	}

	/* The composer stays at the foot of the window so it is within reach on a long thread. */
	.composer {
		position: sticky;
		bottom: 0;
		display: grid;
		gap: var(--space-3);
		max-width: 52rem;
		padding: var(--space-3) 0 var(--space-4);
		border-top: var(--rule-width) solid var(--rule);
		background: var(--paper);
	}

	@media (max-width: 30rem) {
		.turn {
			padding-left: var(--space-3);
			padding-right: var(--space-3);
		}
	}
</style>
