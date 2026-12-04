<script>
	// Assistant: a conversation about the demo portfolio. Replies stream in as plain text (never
	// as markup), one line says what each tool is doing, and an entry the assistant prepares
	// appears on a card that records it only when the person presses "Record".
	import { onMount, tick } from 'svelte';
	import { initAuth } from '$lib/auth.svelte.js';
	import { initVault } from '$lib/vault.svelte.js';
	import { chat, ask, decide, stop, reset, MESSAGES } from '$lib/agent/chat.svelte.js';
	import ConfirmCard from '$lib/components/ConfirmCard.svelte';
	import Status from '$lib/components/Status.svelte';

	const EXAMPLES = [
		'How is my portfolio split across buckets, and is anything outside its range?',
		'How are my savings goals doing?',
		'Record a buy of 10 WRLD on Alpha at 107.08 USD today.'
	];

	let draft = $state('');
	/** @type {HTMLElement | undefined} */
	let end = $state();

	onMount(() => {
		initAuth();
		initVault();
	});

	// Keep the newest line in view while a reply streams in.
	$effect(() => {
		chat.items.length;
		chat.items.at(-1)?.text;
		chat.pending;
		tick().then(() => end?.scrollIntoView({ block: 'end' }));
	});

	function send(text) {
		const value = text.trim();
		if (!value) return;
		draft = '';
		ask(value);
	}

	function onKeydown(event) {
		if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
			event.preventDefault();
			if (!chat.busy && !chat.pending) send(draft);
		}
	}

	let unavailable = $derived(chat.reason === 'own-book' ? MESSAGES.ownBook : MESSAGES.disabled);
</script>

<svelte:head>
	<title>Assistant | Blue Ledger</title>
</svelte:head>

<div class="page-head">
	<h1>Assistant</h1>
	<p>Ask about the portfolio in plain language, or describe an operation and review the entry before it is recorded.</p>
</div>

{#if chat.reason === 'loading'}
	<div class="section"><Status state="loading" lines={4} /></div>
{:else if !chat.available}
	<p class="notice section" role="status">{unavailable}</p>
{:else}
	<p class="notice banner" role="note">
		Fictional data. Your messages go to Claude through this site. Entries you record stay in this chat.
	</p>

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
				<p class="activity">{item.text}…</p>
			{:else if item.kind === 'recorded'}
				<div class="notice ok recorded">
					<p>Recorded in this chat's copy of the demo book.</p>
					<pre>{item.text}</pre>
				</div>
			{:else if item.kind === 'error'}
				<p class="notice alert" role="alert">{item.text}</p>
			{:else}
				<p class="muted small note">{item.text}</p>
			{/if}
		{/each}

		{#if chat.pending}
			<ConfirmCard entry={chat.pending.entry} summary={chat.pending.summary} onDecide={decide} />
		{/if}
		<div bind:this={end} class="end"></div>
	</div>

	<form
		class="composer"
		onsubmit={(e) => {
			e.preventDefault();
			if (!chat.busy && !chat.pending) send(draft);
		}}
	>
		<div class="field">
			<label for="message">Message</label>
			<textarea
				id="message"
				rows="2"
				bind:value={draft}
				onkeydown={onKeydown}
				disabled={chat.pending !== null}
				placeholder={chat.pending ? 'Answer the card above first.' : 'Ask a question or describe an operation'}
				spellcheck="true"
			></textarea>
		</div>
		<div class="actions">
			{#if chat.busy}
				<button class="btn" type="button" onclick={stop}>Stop</button>
			{:else}
				<button class="btn primary" type="submit" disabled={chat.pending !== null || !draft.trim()}>Send</button>
			{/if}
			{#if chat.items.length > 0}
				<button class="btn small" type="button" onclick={reset}>New chat</button>
			{/if}
		</div>
	</form>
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
		color: var(--ink-soft);
		font-family: var(--font-figure);
		font-size: var(--step--1);
	}

	.note {
		max-width: none;
	}

	.recorded pre {
		margin: var(--space-2) 0 0;
		overflow-x: auto;
		font-family: var(--font-figure);
		font-size: var(--step--1);
		line-height: 1.6;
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
