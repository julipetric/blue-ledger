<script>
	// Header account control. Signed out it is a link to the sign-in page (only when the API
	// reports that accounts exist). Signed in it opens a panel with who is signed in, which
	// portfolio the views show, the guest notice and Sign out.
	import { goto } from '$app/navigation';
	import { auth, account, isSignedIn, signOut, deleteBook } from '$lib/auth.svelte.js';

	let open = $state(false);
	let confirming = $state(false);
	let busy = $state(false);
	let error = $state(null);
	let root = $state();

	let user = $derived(auth.session?.user);
	let guest = $derived(!!(user?.is_anonymous ?? account.user?.anonymous));
	let who = $derived(guest ? 'Guest' : (user?.email ?? account.user?.email ?? 'Account'));
	let portfolio = $derived(account.book ? 'Your portfolio' : 'Demo');

	function close() {
		open = false;
		confirming = false;
		error = null;
	}

	function onkeydown(e) {
		if (e.key === 'Escape' && open) {
			close();
			root?.querySelector('button')?.focus();
		}
	}

	// Focus or a click landing outside the menu closes the panel. The event path is read, not
	// `e.target`: a click on a button the panel replaces while handling it (the delete
	// confirmation) reaches this listener with a target that is no longer in the document.
	function leave(e) {
		if (open && root && !e.composedPath().includes(root)) close();
	}

	async function out() {
		busy = true;
		try {
			await signOut();
			close();
			goto('/');
		} catch (e) {
			error = e.message;
		} finally {
			busy = false;
		}
	}

	async function removeBook() {
		busy = true;
		error = null;
		try {
			await deleteBook();
			close();
		} catch (e) {
			error = e.message;
		} finally {
			busy = false;
		}
	}
</script>

<svelte:window {onkeydown} onclick={leave} onfocusin={leave} />

{#if auth.available}
	{#if isSignedIn()}
		<div class="menu" bind:this={root}>
			<button
				class="trigger"
				type="button"
				aria-expanded={open}
				aria-controls="account-panel"
				onclick={() => (open ? close() : (open = true))}
			>
				<span class="who">{who}</span>
				<span class="tag" class:soft={portfolio === 'Demo'}>{portfolio}</span>
			</button>
			{#if open}
				<div class="panel card" id="account-panel">
					<p><strong>{who}</strong></p>
					<p class="muted small">
						{account.book ? 'The pages show your own portfolio.' : 'The pages show the demo portfolio.'}
					</p>
					{#if guest}
						<p class="notice small">
							Guest data may be deleted at any time. Sign up to keep your portfolio.
						</p>
						{#if account.book}
							{#if confirming}
								<p class="small" id="delete-q">Delete your portfolio and its settings? This cannot be undone.</p>
								<div class="actions">
									<button class="btn danger small" type="button" disabled={busy} onclick={removeBook}>
										Delete portfolio
									</button>
									<button class="btn small" type="button" onclick={() => (confirming = false)}>Keep it</button>
								</div>
							{:else}
								<button class="btn small" type="button" onclick={() => (confirming = true)}>
									Delete my portfolio
								</button>
							{/if}
						{/if}
					{/if}
					{#if error}<p class="notice alert small" role="alert">{error}</p>{/if}
					<button class="btn small" type="button" disabled={busy} onclick={out}>Sign out</button>
				</div>
			{/if}
		</div>
	{:else}
		<a class="signin" href="/login">Sign in</a>
	{/if}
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
		right: 0;
		z-index: 10;
		display: grid;
		gap: var(--space-3);
		justify-items: start;
		width: min(20rem, 90vw);
		margin-top: var(--space-1);
		padding: var(--space-4);
		box-shadow: 0 6px 24px rgb(0 0 0 / 0.18);
	}

	.panel p {
		overflow-wrap: anywhere;
	}
</style>
