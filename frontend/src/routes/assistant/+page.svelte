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
	let end = $state();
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

	// Keep the newest line in view while a reply streams in.
	$effect(() => {
		chat.items.length;
		chat.items.at(-1)?.text;
		chat.busy;
		phase;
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
	<div class="section"><Status state="loading" lines={4} /></div>
{:else if !auth.assistant}
	<p class="notice section" role="status">{t('assistant.unavailable')}</p>
{:else if !isSignedIn()}
	<p class="notice section" role="status">
		{t('assistant.signedOut')}
		{#if auth.available}
			{@const [before, after] = t('assistant.signedOut.cta', { link: '{link}' }).split('{link}')}
			{before}<a href="/login">{t('assistant.signedOut.link')}</a>{after}
		{/if}
	</p>
{:else if auth.loadError}
	<p class="notice alert section" role="alert">{auth.loadError}</p>
{:else if !hasBook}
	<p class="notice section" role="status">{t('assistant.needsBook')}</p>
{:else}
	{#if !consented}
		<ConsentPanel />
	{:else}
		<div class="thread" role="log" aria-live="off" aria-busy={chat.busy} aria-label={t('assistant.thread')}>
			{#if chat.items.length === 0}
				<div class="examples">
					<p class="muted">{t('assistant.tryThese')}</p>
					<ul>
						{#each EXAMPLES as example}
							<li>
								<button class="btn example" type="button" onclick={() => send(t(example))}>{t(example)}</button>
							</li>
						{/each}
					</ul>
				</div>
			{/if}

			{#each chat.items as item (item.id)}
				{#if item.kind === 'user'}
					<div class="turn you"><span class="who">{t('assistant.you')}</span><p>{item.text}</p></div>
				{:else if item.kind === 'assistant'}
					<div class="turn bot"><span class="who">{t('assistant.assistant')}</span><p>{line(item)}</p></div>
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
			<div bind:this={end} class="end"></div>
		</div>
		<p class="sr-only" role="status">{announcement}</p>

		<form
			class="composer"
			onsubmit={(e) => {
				e.preventDefault();
				send(draft);
			}}
		>
			<div class="field">
				<label for="message">{t('assistant.message')}</label>
				<textarea
					id="message"
					rows="2"
					maxlength={MAX_MESSAGE}
					bind:this={input}
					bind:value={draft}
					onkeydown={onKeydown}
					disabled={waiting}
					placeholder={waiting ? t(ANSWER_FIRST) : t('assistant.placeholder')}
					spellcheck="true"
				></textarea>
			</div>
			<div class="actions">
				{#if chat.busy}
					<button class="btn primary" type="button" disabled aria-busy="true">
						<span class="dots" aria-hidden="true"><i></i><i></i><i></i><b>…</b></span>
						{t('assistant.busy')}
					</button>
					<button class="btn" type="button" onclick={stop}>{t('assistant.stop')}</button>
				{:else}
					<button class="btn primary" type="submit" disabled={waiting || !draft.trim()}>{t('assistant.send')}</button>
				{/if}
				{#if chat.items.length > 0}
					<button class="btn small" type="button" onclick={reset}>{t('assistant.newConversation')}</button>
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
		padding-left: var(--space-4);
		font-size: var(--step--1);
	}

	.sr-only {
		position: absolute;
		width: 1px;
		height: 1px;
		margin: -1px;
		padding: 0;
		overflow: hidden;
		clip-path: inset(50%);
		white-space: nowrap;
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
