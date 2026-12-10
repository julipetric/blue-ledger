<script>
	// Header account control. Signed out it links to the sign-in page. Signed in, or in a
	// sandbox, it opens a panel: who is signed in, and the actions on the portfolio (export,
	// delete) and the session (sign out). Each destructive action asks for confirmation inside
	// the panel. A sandbox is deleted by its expiry or by signing out, so only an account is
	// offered the deletion of its portfolio. Deleting the account itself is on the Privacy & data
	// page, which the panel links to beside the account's security settings.
	import { goto } from '$app/navigation';
	import { auth, isSandbox, isSignedIn, signOut } from '$lib/auth.svelte.js';
	import { account, deleteBook, exportAll, messagesOf } from '$lib/account.svelte.js';
	import { downloadText } from '$lib/download.js';

	/** @type {'main' | 'delete-book' | 'leave-sandbox'} */
	let view = $state('main');
	let open = $state(false);
	let busy = $state(false);
	let error = $state(null);
	let done = $state(null);
	let root = $state();

	let sandbox = $derived(isSandbox());
	let hasBook = $derived(!!account.book);
	let who = $derived(sandbox ? 'Sandbox' : (account.user?.email ?? auth.session?.user?.email ?? 'Account'));
	let tag = $derived(sandbox ? 'Temporary' : hasBook ? 'Your portfolio' : 'No portfolio');

	function show(v) {
		view = v;
		error = null;
		done = null;
	}

	function close() {
		open = false;
		view = 'main';
		error = null;
		done = null;
	}

	function onkeydown(e) {
		if (e.key === 'Escape' && open) {
			close();
			root?.querySelector('button')?.focus();
		}
	}

	// Focus or a click landing outside the menu closes the panel. The event path is read, not
	// `e.target`: a click on a button the panel replaces while handling it (a confirmation)
	// reaches this listener with a target that is no longer in the document. Clicks the page
	// makes itself (the download link) are not the person's and are ignored.
	function leave(e) {
		if (e.isTrusted && open && root && !e.composedPath().includes(root)) close();
	}

	/** Runs `action`, showing its error in the panel; resolves to whether it succeeded. */
	async function run(action) {
		busy = true;
		error = null;
		done = null;
		try {
			await action();
			return true;
		} catch (e) {
			error = messagesOf(e).join(' ');
			return false;
		} finally {
			busy = false;
		}
	}

	const stamp = () => new Date().toLocaleDateString('en-CA');

	async function out() {
		if (await run(() => signOut('local'))) {
			close();
			goto('/');
		}
	}

	async function download() {
		if (
			await run(async () => {
				downloadText(`blue-ledger-export-${stamp()}.json`, JSON.stringify(await exportAll(), null, 2), 'application/json');
			})
		) {
			done = 'Your export was downloaded.';
		}
	}

	async function removeBook() {
		if (await run(deleteBook)) {
			show('main');
			done = 'Portfolio deleted.';
		}
	}
</script>

<svelte:window {onkeydown} onclick={leave} onfocusin={leave} />

{#if isSignedIn() && !auth.needsCode}
	<div class="menu" bind:this={root}>
		<button
			class="trigger"
			type="button"
			aria-expanded={open}
			aria-controls="account-panel"
			onclick={() => (open ? close() : (open = true))}
		>
			<span class="who">{who}</span>
			<span class="tag" class:soft={!hasBook}>{tag}</span>
		</button>
		{#if open}
			<div class="panel card" id="account-panel">
				<p><strong>{who}</strong></p>

				{#if view === 'main'}
					{#if sandbox}
						<p class="muted small">
							A sandbox is a temporary copy of the demo portfolio. It is deleted 7 days after you last use it.
						</p>
						<a class="btn small primary" href="/login" onclick={close}>Create an account</a>
					{:else}
						<p class="muted small">
							{hasBook ? 'The pages show your own portfolio.' : 'The pages show the demo portfolio.'}
						</p>
					{/if}
					<div class="actions">
						<button class="btn small" type="button" disabled={busy} onclick={download}>Export my data</button>
						{#if hasBook && !sandbox}
							<button class="btn small" type="button" onclick={() => show('delete-book')}>Delete my portfolio</button>
						{/if}
					</div>
					{#if !sandbox}
						<a class="small" href="/settings#account-h" onclick={close}>Security</a>
					{/if}
					<a class="small" href="/privacy" onclick={close}>Privacy &amp; data</a>
					<button class="btn small" type="button" disabled={busy} onclick={() => (sandbox ? show('leave-sandbox') : out())}>
						Sign out
					</button>

				{:else if view === 'delete-book'}
					<p class="small">Delete your portfolio, its settings and its conversations? This cannot be undone.</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={removeBook}>Delete portfolio</button>
						<button class="btn small" type="button" onclick={() => show('main')}>Keep it</button>
					</div>

				{:else if view === 'leave-sandbox'}
					<p class="small">A sandbox cannot be opened again once you sign out. It is deleted after 7 days.</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={out}>Sign out</button>
						<button class="btn small" type="button" onclick={() => show('main')}>Stay</button>
					</div>
				{/if}

				{#if error}<p class="notice alert small" role="alert">{error}</p>{/if}
				{#if done}<p class="notice ok small" role="status">{done}</p>{/if}
			</div>
		{/if}
	</div>
{:else}
	<a class="signin" href="/login">Sign in</a>
{/if}

<style>
	.menu {
		position: relative;
		min-width: 0;
		margin-bottom: var(--space-3);
	}

	.trigger,
	.signin {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
		padding: var(--space-1) var(--space-3);
		border: var(--rule-width) solid var(--rule-strong);
		border-radius: var(--radius);
		background: transparent;
		color: var(--ink);
		font: inherit;
		font-size: var(--step--1);
		text-decoration: none;
		cursor: pointer;
		max-width: 100%;
	}

	.signin {
		margin-bottom: var(--space-3);
	}

	.who {
		min-width: 0;
		max-width: 14rem;
		overflow: hidden;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.panel {
		position: absolute;
		left: 0;
		z-index: 10;
		display: grid;
		gap: var(--space-3);
		justify-items: start;
		width: min(23rem, calc(100vw - 2 * var(--space-4)));
		margin-top: var(--space-1);
		padding: var(--space-4);
		box-shadow: 0 6px 24px rgb(0 0 0 / 0.18);
	}

	.panel p {
		overflow-wrap: anywhere;
	}

	@media (min-width: 40rem) {
		.panel {
			right: 0;
			left: auto;
		}
	}
</style>
