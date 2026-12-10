<script>
	// Assistant: a conversation about the signed-in portfolio. Replies stream in as plain text
	// (never as markup), one muted line says what the assistant read, and an entry it prepares
	// appears on a card that records it only when the person presses "Record". The assistant is
	// off until the person turns it on from the consent screen, which lists what is sent to
	// Anthropic to answer.
	import { onMount, tick, untrack } from 'svelte';
	import { page } from '$app/state';
	import { auth, initAuth, isSignedIn } from '$lib/auth.svelte.js';
	import { account } from '$lib/account.svelte.js';
	import { t, tm } from '$lib/i18n.svelte.js';
	import { chat, canAsk, ask, decide, stop, reset, adopt } from '$lib/assistant.svelte.js';
	import { ANSWER_FIRST, OUTCOMES, pendingPhase } from '$lib/assistant.js';
	import ConfirmCard from '$lib/components/ConfirmCard.svelte';
	import ConsentPanel from '$lib/components/ConsentPanel.svelte';
	import Status from '$lib/components/Status.svelte';
	import LedgerArt from '$lib/components/art/LedgerArt.svelte';

	const EXAMPLES = ['assistant.example.split', 'assistant.example.goals', 'assistant.example.record'];

	/** The label of each phase that has a status row of its own. */
	const PHASE_LABELS = {
		thinking: 'assistant.thinking',
		recording: 'assistant.recording',
		discarding: 'assistant.discarding'
	};

	// The server refuses a longer message (backend/guard.py, MAX_CHARS).
	const MAX_MESSAGE = 2000;

	let ready = $state(false);
	let draft = $state('');
	/** @type {HTMLElement | undefined} */
	let thread = $state();
	/** @type {HTMLTextAreaElement | undefined} */
	let input = $state();

	// `?q=` pre-fills the composer so a suggested question can be reviewed and sent by the
	// person; it is never sent on its own. A value over the message limit is ignored.
	onMount(async () => {
		const q = page.url.searchParams.get('q');
		if (q && q.length <= MAX_MESSAGE) draft = q;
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
	let phase = $derived(pendingPhase(chat));

	/** One line of a transcript item: a message key (with its params) or text from the server. */
	const line = (item) => (item.params ? t(item.text, item.params) : tm(item.text));

	// Screen readers hear the status row appear and then the finished reply once, not each
	// chunk of it: the thread itself is not a live region.
	let announcement = $state('');
	let wasBusy = false;
	$effect(() => {
		const busy = chat.busy;
		const last = chat.items.at(-1);
		untrack(() => {
			if (busy) announcement = '';
			else if (wasBusy && last?.kind === 'assistant') announcement = line(last);
			wasBusy = busy;
		});
	});

	// A message the server refused for want of consent goes back into the composer.
	$effect(() => {
		const text = chat.returned;
		if (text === null) return;
		draft = text;
		chat.returned = null;
	});

	// Keep the newest line in view while a reply streams in. Only the thread scrolls; the page
	// stays where it is.
	$effect(() => {
		chat.items.length;
		chat.items.at(-1)?.text;
		chat.busy;
		phase;
		tick().then(() => thread?.scrollTo({ top: thread.scrollHeight }));
	});

	// The composer grows with its text up to a ceiling, then scrolls.
	const MAX_COMPOSER_HEIGHT = 176;
	function grow() {
		if (!input) return;
		input.style.height = 'auto';
		input.style.height = `${Math.min(input.scrollHeight + 2, MAX_COMPOSER_HEIGHT)}px`;
	}

	$effect(() => {
		draft;
		waiting;
		tick().then(grow);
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
</script>

<svelte:head>
	<title>{t('assistant.title')}</title>
</svelte:head>

<div class="page-head">
	<h1>{t('assistant.heading')}</h1>
	<p>{t('assistant.intro')}</p>
</div>

{#if sandbox}
	<p class="notice banner" role="note">{t('assistant.sandbox')}</p>
{/if}

{#if !ready || (isSignedIn() && !account.ready && !auth.loadError)}
	<div class="panel column"><Status state="loading" lines={4} /></div>
{:else if !auth.assistant}
	<section class="panel column state" role="status">
		<h2>{t('assistant.heading')}</h2>
		<p>{t('assistant.unavailable')}</p>
	</section>
{:else if !isSignedIn()}
	<section class="panel column state" role="status">
		<h2>{t('assistant.heading')}</h2>
		<p>
			{t('assistant.signedOut')}
			{#if auth.available}
				{@const [before, after] = t('assistant.signedOut.cta', { link: '{link}' }).split('{link}')}
				{before}<a href="/login">{t('assistant.signedOut.link')}</a>{after}
			{/if}
		</p>
	</section>
{:else if auth.loadError}
	<p class="notice alert column" role="alert">{auth.loadError}</p>
{:else if !hasBook}
	<section class="panel column state" role="status">
		<h2>{t('assistant.heading')}</h2>
		<p>{t('assistant.needsBook')}</p>
	</section>
{:else}
	{#if !consented}
		<div class="panel column"><ConsentPanel /></div>
	{:else}
		<div class="panel column chat">
			<div
				class="thread"
				role="log"
				aria-live="off"
				aria-busy={chat.busy}
				aria-label={t('assistant.thread')}
				bind:this={thread}
			>
				{#if chat.items.length === 0}
					<div class="examples">
						<LedgerArt />
						<p class="muted">{t('assistant.tryThese')}</p>
						<ul>
							{#each EXAMPLES as example}
								<li>
									<button class="example" type="button" onclick={() => send(t(example))}>{t(example)}</button>
								</li>
							{/each}
						</ul>
					</div>
				{/if}

				{#each chat.items as item (item.id)}
					{#if item.kind === 'user'}
						<div class="turn you"><span class="sr-only">{t('assistant.you')}</span><p>{item.text}</p></div>
					{:else if item.kind === 'assistant'}
						<div class="turn bot"><span class="sr-only">{t('assistant.assistant')}</span><p>{line(item)}</p></div>
					{:else if item.kind === 'activity'}
						<p class="activity">{item.text}</p>
					{:else if item.kind === 'card'}
						<ConfirmCard
							entry={item.entry}
							summary={item.summary}
							busy={item.sending}
							outcome={item.outcome === null ? null : t(OUTCOMES[item.outcome])}
							onDecide={answer}
						/>
					{:else if item.kind === 'error'}
						<p class="notice alert" role="alert">{line(item)}</p>
					{/if}
				{/each}
				{#if phase === 'streaming'}
					<span class="dots trailing" aria-hidden="true"><i></i><i></i><i></i><b>…</b></span>
				{:else if phase}
					<p class="working" role="status">
						<span class="dots" aria-hidden="true"><i></i><i></i><i></i><b>…</b></span>
						<span>{t(PHASE_LABELS[phase])}</span>
					</p>
				{/if}
			</div>
			<p class="sr-only" role="status">{announcement}</p>

			<form
				class="composer"
				onsubmit={(e) => {
					e.preventDefault();
					send(draft);
				}}
			>
				<label class="sr-only" for="message">{t('assistant.message')}</label>
				<div class="entry">
					<textarea
						id="message"
						rows="1"
						maxlength={MAX_MESSAGE}
						bind:this={input}
						bind:value={draft}
						onkeydown={onKeydown}
						disabled={waiting}
						placeholder={waiting ? t(ANSWER_FIRST) : t('assistant.placeholder')}
						spellcheck="true"
					></textarea>
					{#if chat.busy}
						<button class="btn primary send" type="button" disabled aria-busy="true">
							<span class="dots" aria-hidden="true"><i></i><i></i><i></i><b>…</b></span>
							<span class="send-label">{t('assistant.busy')}</span>
						</button>
					{:else}
						<button class="btn primary send" type="submit" disabled={waiting || !draft.trim()}>
							<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 19V5M5.5 11.5L12 5l6.5 6.5" /></svg>
							<span class="send-label">{t('assistant.send')}</span>
						</button>
					{/if}
				</div>
				{#if chat.busy || chat.items.length > 0}
					<div class="actions">
						{#if chat.busy}
							<button class="btn small" type="button" onclick={stop}>{t('assistant.stop')}</button>
						{/if}
						{#if chat.items.length > 0}
							<button class="btn small quiet" type="button" onclick={reset}>{t('assistant.newConversation')}</button>
						{/if}
					</div>
				{/if}
			</form>
		</div>
	{/if}
{/if}

<style>
	.banner {
		margin-bottom: var(--space-4);
		max-width: var(--measure);
		background: var(--sun-wash);
		border-left-color: var(--amber);
		color: var(--sun-ink);
		font-size: var(--step--1);
	}

	/* The conversation column: wide enough for a 70-character line plus the panel's padding. */
	.column {
		max-width: 46rem;
		margin-top: 0;
	}

	.state {
		display: grid;
		gap: var(--space-2);
	}

	/* The chat panel is a fixed-height frame: the thread scrolls inside it and the composer stays
	   at its foot. */
	.chat {
		display: flex;
		flex-direction: column;
		height: clamp(26rem, calc(100dvh - 16rem), 52rem);
		padding: 0;
		overflow: hidden;
	}

	.thread {
		display: grid;
		flex: 1;
		align-content: start;
		gap: var(--space-4);
		min-height: 0;
		padding: var(--space-5);
		overflow-y: auto;
		overscroll-behavior: contain;
	}

	.examples > :global(svg) {
		display: block;
		max-width: 100%;
		height: auto;
		margin: 0 auto var(--space-4);
	}

	.examples ul {
		display: grid;
		gap: var(--space-2);
		margin: var(--space-3) 0 0;
		padding: 0;
		list-style: none;
	}

	.example {
		width: 100%;
		min-height: 2.75rem;
		padding: var(--space-2) var(--space-4);
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-control);
		background: transparent;
		color: var(--ink);
		font: inherit;
		text-align: left;
		cursor: pointer;
		transition:
			background-color 120ms ease,
			border-color 120ms ease;
	}

	.example:hover {
		border-color: var(--control-border);
		background: var(--band);
	}

	.turn {
		min-width: 0;
	}

	/* Replies are text, not markup: line breaks the model wrote are kept and nothing else is
	   interpreted. Long words wrap instead of widening the page. */
	.turn p {
		white-space: pre-wrap;
		overflow-wrap: anywhere;
		line-height: 1.6;
	}

	/* The person's messages are ink bubbles on the right; the assistant's replies are plain text on
	   the sheet. Ink inverts with the theme, so the pair keeps its contrast in both. */
	.you {
		justify-self: end;
		max-width: min(85%, 34rem);
		padding: var(--space-3) var(--space-4);
		border-radius: 1.1rem 1.1rem 0.3rem 1.1rem;
		background: var(--ink);
		color: var(--sheet);
	}

	.activity {
		margin: 0;
		color: var(--ink-soft);
		font-family: var(--font-figure);
		font-size: var(--step--1);
	}

	/* Progress indicator: three dots that pulse in turn. Under reduced motion they give way to a
	   static ellipsis. The currentColor makes it follow the text it sits beside. */
	.dots {
		display: inline-flex;
		align-items: center;
		gap: 0.25em;
		color: var(--ink-soft);
	}

	.dots i {
		width: 0.4em;
		height: 0.4em;
		border-radius: 50%;
		background: currentColor;
		animation: dot 1.2s ease-in-out infinite;
	}

	.dots i:nth-child(2) {
		animation-delay: 0.2s;
	}

	.dots i:nth-child(3) {
		animation-delay: 0.4s;
	}

	.dots b {
		display: none;
		font-weight: 400;
	}

	@keyframes dot {
		0%,
		80%,
		100% {
			opacity: 0.25;
		}
		40% {
			opacity: 1;
		}
	}

	@media (prefers-reduced-motion: reduce) {
		.dots i {
			display: none;
			animation: none;
		}

		.dots b {
			display: inline;
		}
	}

	.btn .dots {
		color: inherit;
	}

	.working {
		display: flex;
		align-items: center;
		gap: var(--space-2);
		margin: 0;
		color: var(--ink-soft);
		font-size: var(--step--1);
	}

	/* Under a growing reply the indicator stays small and quiet. */
	.trailing {
		justify-self: start;
		font-size: var(--step--1);
	}

	.composer {
		display: grid;
		gap: var(--space-2);
		padding: var(--space-3) var(--space-4) var(--space-4);
		border-top: var(--rule-width) solid var(--rule);
		background: var(--sheet);
	}

	.entry {
		display: grid;
		grid-template-columns: minmax(0, 1fr) auto;
		align-items: end;
		gap: var(--space-2);
	}

	.entry textarea {
		min-height: 2.75rem;
		max-height: 11rem;
		padding: 0.6rem var(--space-3);
		font-family: var(--font-ui);
		font-size: var(--step-0);
		line-height: 1.4;
		resize: none;
	}

	.send {
		min-height: 2.75rem;
		padding: 0 var(--space-4);
	}

	.send svg {
		width: 1.1rem;
		height: 1.1rem;
		fill: none;
		stroke: currentColor;
		stroke-width: 2;
		stroke-linecap: round;
		stroke-linejoin: round;
	}

	.quiet {
		border-color: transparent;
		background: transparent;
		color: var(--ink-soft);
	}

	@media (max-width: 36rem) {
		.thread {
			padding: var(--space-4);
		}

		/* On a narrow screen the send button is its icon alone; its label stays for screen readers. */
		.send {
			width: 2.75rem;
			padding: 0;
		}

		.send-label {
			position: absolute;
			width: 1px;
			height: 1px;
			overflow: hidden;
			clip-path: inset(50%);
			white-space: nowrap;
		}

		.you {
			max-width: 92%;
		}
	}
</style>
