<script>
	// Account control in the rail's foot and the top bar. Signed out it links to the sign-in
	// page. Signed in, or in a sandbox, it opens a popover (upward from the rail, downward from
	// the top bar): who is signed in, and the actions on the portfolio (export,
	// delete) and the session (sign out). Each destructive action asks for confirmation inside
	// the panel. A sandbox is deleted by its expiry or by signing out, so only an account is
	// offered the deletion of its portfolio. Deleting the account itself is on the Privacy & data
	// page, which the panel links to beside the account's security settings.
	import { goto } from '$app/navigation';
	import { auth, isSandbox, isSignedIn, signOut } from '$lib/auth.svelte.js';
	import { account, deleteBook, exportAll, messagesOf } from '$lib/account.svelte.js';
	import { downloadText } from '$lib/download.js';
	import { t, tm } from '$lib/i18n.svelte.js';

	/** @type {'main' | 'delete-book' | 'leave-sandbox'} */
	let view = $state('main');
	let open = $state(false);
	let busy = $state(false);
	/** Raw messages of the failed action: catalog keys or server text. */
	let error = $state(null);
	/** Catalog key of the confirmation shown after an action. */
	let done = $state(null);
	let root = $state();

	let sandbox = $derived(isSandbox());
	let hasBook = $derived(!!account.book);
	let who = $derived(
		sandbox ? t('account.menu.sandbox') : (account.user?.email ?? auth.session?.user?.email ?? t('account.menu.account'))
	);
	let tag = $derived(
		sandbox ? t('account.menu.tag.temporary') : hasBook ? t('account.menu.tag.portfolio') : t('account.menu.tag.none')
	);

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
			error = messagesOf(e);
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
			done = 'account.menu.exported';
		}
	}

	async function removeBook() {
		if (await run(deleteBook)) {
			show('main');
			done = 'account.menu.deleted';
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
			<div class="popover" id="account-panel">
				<p><strong>{who}</strong></p>

				{#if view === 'main'}
					{#if sandbox}
						<p class="muted small">{t('account.menu.sandboxNote')}</p>
						<a class="btn small primary" href="/login" onclick={close}>{t('account.menu.createAccount')}</a>
					{:else}
						<p class="muted small">
							{hasBook ? t('account.menu.showsOwn') : t('account.menu.showsDemo')}
						</p>
					{/if}
					<div class="actions">
						<button class="btn small" type="button" disabled={busy} onclick={download}>{t('account.menu.export')}</button>
						{#if hasBook && !sandbox}
							<button class="btn small" type="button" onclick={() => show('delete-book')}>{t('account.menu.deleteBook')}</button>
						{/if}
					</div>
					{#if !sandbox}
						<a class="small" href="/settings#account-h" onclick={close}>{t('account.menu.security')}</a>
					{/if}
					<a class="small" href="/privacy" onclick={close}>{t('account.menu.privacy')}</a>
					<button class="btn small" type="button" disabled={busy} onclick={() => (sandbox ? show('leave-sandbox') : out())}>
						{t('account.menu.signOut')}
					</button>

				{:else if view === 'delete-book'}
					<p class="small">{t('account.menu.deleteBookConfirm')}</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={removeBook}>{t('account.menu.deleteBookButton')}</button>
						<button class="btn small" type="button" onclick={() => show('main')}>{t('account.menu.keepIt')}</button>
					</div>

				{:else if view === 'leave-sandbox'}
					<p class="small">{t('account.menu.leaveSandbox')}</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={out}>{t('account.menu.signOut')}</button>
						<button class="btn small" type="button" onclick={() => show('main')}>{t('account.menu.stay')}</button>
					</div>
				{/if}

				{#if error}<p class="notice alert small" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
				{#if done}<p class="notice ok small" role="status">{t(done)}</p>{/if}
			</div>
		{/if}
	</div>
{:else}
	<a class="signin" href="/login">{t('account.menu.signIn')}</a>
{/if}

<style>
	/* In the rail the menu is the full width of the foot; in the top bar it is as wide as its
	   label, and the popover anchors to the bar itself. */
	.menu {
		position: static;
		min-width: 0;
	}

	.trigger,
	.signin {
		display: inline-flex;
		align-items: center;
		gap: var(--space-2);
		max-width: 100%;
		min-height: var(--control-height-small);
		padding: 0 var(--space-3);
		border: var(--rule-width) solid var(--control-border);
		border-radius: var(--radius-control);
		background: var(--sheet);
		color: var(--ink);
		font: inherit;
		font-size: var(--step--1);
		font-weight: 600;
		text-decoration: none;
		cursor: pointer;
		transition:
			background-color 120ms ease,
			border-color 120ms ease;
	}

	.trigger:hover,
	.signin:hover {
		border-color: var(--ink-soft);
		background: var(--band);
	}

	.trigger[aria-expanded='true'] {
		border-color: var(--accent);
	}

	.who {
		flex: 1;
		min-width: 0;
		max-width: 9rem;
		overflow: hidden;
		text-align: left;
		text-overflow: ellipsis;
		white-space: nowrap;
	}

	.popover {
		position: absolute;
		top: 100%;
		right: var(--space-3);
		z-index: 10;
		display: grid;
		gap: var(--space-3);
		justify-items: start;
		width: min(23rem, calc(100vw - 2 * var(--space-3)));
		margin-top: var(--space-1);
	}

	.popover p {
		overflow-wrap: anywhere;
	}

	@media (min-width: 64rem) {
		.menu {
			position: relative;
		}

		.trigger,
		.signin {
			display: flex;
			width: 100%;
			min-height: var(--control-height);
		}

		.signin {
			justify-content: center;
			border-color: var(--accent);
			background: var(--accent);
			color: var(--on-accent);
		}

		.signin:hover {
			border-color: color-mix(in srgb, var(--accent) 88%, var(--ink));
			background: color-mix(in srgb, var(--accent) 88%, var(--ink));
		}

		.who {
			max-width: none;
		}

		/* The popover opens upward over the page, starting at the rail's left edge. */
		.popover {
			top: auto;
			right: auto;
			bottom: 100%;
			left: 0;
			width: min(21rem, calc(100vw - var(--rail-width)));
			margin: 0 0 var(--space-1);
		}
	}
</style>
