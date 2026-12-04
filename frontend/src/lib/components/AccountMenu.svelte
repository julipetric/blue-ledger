<script>
	// Header account control. Signed out it links to the sign-in page. With a guest portfolio
	// or an account it opens a panel: who is signed in, and the actions on the portfolio (lock,
	// change password, export, import, delete). Each destructive or file action asks for its
	// details inside the panel.
	import { goto } from '$app/navigation';
	import { auth, isSignedIn } from '$lib/auth.svelte.js';
	import {
		vault,
		lock,
		signOutAll,
		deleteBook,
		deleteGuest,
		deleteAccountData,
		changePassword,
		exportBackup,
		exportJournal,
		importBackup,
		messagesOf
	} from '$lib/vault.svelte.js';
	import { downloadText } from '$lib/download.js';
	import { passwordProblem, MIN_LENGTH, PASSWORD_HINT } from '$lib/password.js';

	/** @type {'main' | 'password' | 'import' | 'plain' | 'delete-book' | 'delete-vault' | 'delete-guest'} */
	let view = $state('main');
	let open = $state(false);
	let busy = $state(false);
	let error = $state(null);
	let done = $state(null);
	let root = $state();

	let current = $state('');
	let next = $state('');
	let again = $state('');
	let file = $state(null);
	let backupPassword = $state('');

	let guest = $derived(vault.mode === 'guest');
	let account = $derived(vault.mode === 'account');
	let locked = $derived(isSignedIn() && !vault.open);
	let who = $derived(guest ? 'Guest' : (vault.email ?? auth.session?.user?.email ?? 'Account'));
	let tag = $derived(guest ? 'This browser' : locked ? 'Locked' : vault.hasBook ? 'Your portfolio' : 'No portfolio');
	let mismatch = $derived(again !== '' && next !== again);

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
		current = next = again = backupPassword = '';
		file = null;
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
		if (await run(signOutAll)) {
			close();
			goto('/');
		}
	}

	async function doLock() {
		lock();
		close();
	}

	async function submitPassword() {
		const problem = passwordProblem(next, vault.email ?? '');
		if (problem) return void (error = problem);
		if (mismatch) return void (error = 'The new passwords do not match.');
		if (
			await run(async () => {
				await changePassword(current, next);
			})
		) {
			current = next = again = '';
			show('main');
			done = 'Password changed. Use the new one from now on.';
		}
	}

	async function backup() {
		if (
			await run(async () => {
				downloadText(`blue-ledger-backup-${stamp()}.json`, await exportBackup(), 'application/json');
			})
		) {
			done = 'Encrypted backup downloaded. It opens with your current password.';
		}
	}

	async function plain() {
		if (
			await run(async () => {
				downloadText(`blue-ledger-${stamp()}.beancount`, exportJournal());
			})
		) {
			show('main');
			done = 'Journal downloaded as an unencrypted .beancount file.';
		}
	}

	async function runImport() {
		if (!file) return void (error = 'Choose a backup file.');
		if (
			await run(async () => {
				await importBackup(await file.text(), backupPassword);
			})
		) {
			backupPassword = '';
			file = null;
			show('main');
			done = 'Backup imported. Your portfolio now holds its contents.';
		}
	}

	async function removeBook() {
		if (await run(deleteBook)) {
			show('main');
			done = 'Portfolio deleted.';
		}
	}

	async function removeGuest() {
		if (await run(deleteGuest)) {
			close();
			goto('/');
		}
	}

	async function removeVault() {
		if (await run(deleteAccountData)) {
			close();
			goto('/');
		}
	}
</script>

<svelte:window {onkeydown} onclick={leave} onfocusin={leave} />

{#if guest || isSignedIn()}
	<div class="menu" bind:this={root}>
		<button
			class="trigger"
			type="button"
			aria-expanded={open}
			aria-controls="account-panel"
			onclick={() => (open ? close() : (open = true))}
		>
			<span class="who">{who}</span>
			<span class="tag" class:soft={!vault.hasBook}>{tag}</span>
		</button>
		{#if open}
			<div class="panel card" id="account-panel">
				<p><strong>{who}</strong></p>

				{#if view === 'main'}
					{#if guest}
						<p class="muted small">Stored only in this browser. Nothing is sent to the server.</p>
						<a class="btn small primary" href="/login" onclick={close}>Create an account</a>
						{#if vault.hasBook}
							<button class="btn small" type="button" onclick={() => show('plain')}>Export journal (.beancount)</button>
							<button class="btn small" type="button" onclick={() => show('delete-guest')}>Delete local portfolio</button>
						{/if}
					{:else if locked}
						<p class="muted small">Your portfolio is locked. Enter your password on the page to open it.</p>
					{:else}
						<p class="muted small">
							{vault.hasBook ? 'The pages show your own portfolio, computed in this browser.' : 'The pages show the demo portfolio.'}
						</p>
						<div class="actions">
							<button class="btn small" type="button" onclick={doLock}>Lock</button>
							<button class="btn small" type="button" onclick={() => show('password')}>Change password</button>
						</div>
						<div class="actions">
							{#if vault.hasBook}
								<button class="btn small" type="button" disabled={busy} onclick={backup}>Export encrypted backup</button>
								<button class="btn small" type="button" onclick={() => show('plain')}>Export .beancount</button>
							{/if}
							<button class="btn small" type="button" onclick={() => show('import')}>Import backup</button>
						</div>
						<div class="actions">
							{#if vault.hasBook}
								<button class="btn small" type="button" onclick={() => show('delete-book')}>Delete my portfolio</button>
							{/if}
							<button class="btn small" type="button" onclick={() => show('delete-vault')}>Delete account data</button>
						</div>
					{/if}

				{:else if view === 'password'}
					<form
						onsubmit={(e) => {
							e.preventDefault();
							submitPassword();
						}}
					>
						<div class="field">
							<label for="pw-current">Current password</label>
							<input id="pw-current" type="password" autocomplete="current-password" required bind:value={current} />
						</div>
						<div class="field">
							<label for="pw-new">New password</label>
							<input id="pw-new" type="password" autocomplete="new-password" minlength={MIN_LENGTH} required aria-describedby="pw-hint" bind:value={next} />
							<p class="muted small" id="pw-hint">{PASSWORD_HINT}</p>
						</div>
						<div class="field">
							<label for="pw-again">Repeat the new password</label>
							<input id="pw-again" type="password" autocomplete="new-password" required bind:value={again} />
						</div>
						<p class="muted small">Your data is not re-encrypted: only the key that opens it is re-wrapped. Nobody can recover a forgotten password.</p>
						<div class="actions">
							<button class="btn primary small" type="submit" disabled={busy || !current || !next || !again}>
								{busy ? 'Changing…' : 'Change password'}
							</button>
							<button class="btn small" type="button" onclick={() => show('main')}>Cancel</button>
						</div>
					</form>

				{:else if view === 'import'}
					<form
						onsubmit={(e) => {
							e.preventDefault();
							runImport();
						}}
					>
						<p class="small">This replaces your current portfolio with the backup's contents.</p>
						<div class="field">
							<label for="imp-file">Backup file (.json)</label>
							<input id="imp-file" type="file" accept=".json,application/json" onchange={(e) => (file = e.currentTarget.files?.[0] ?? null)} />
						</div>
						<div class="field">
							<label for="imp-password">Password the backup was made with</label>
							<input id="imp-password" type="password" autocomplete="off" required bind:value={backupPassword} />
						</div>
						<div class="actions">
							<button class="btn primary small" type="submit" disabled={busy || !file || !backupPassword}>
								{busy ? (vault.stage ? `${vault.stage}…` : 'Importing…') : 'Import'}
							</button>
							<button class="btn small" type="button" onclick={() => show('main')}>Cancel</button>
						</div>
					</form>

				{:else if view === 'plain'}
					<p class="small">The .beancount file is not encrypted: anyone who gets it can read your whole portfolio.</p>
					<div class="actions">
						<button class="btn primary small" type="button" disabled={busy} onclick={plain}>Download unencrypted file</button>
						<button class="btn small" type="button" onclick={() => show('main')}>Cancel</button>
					</div>

				{:else if view === 'delete-book'}
					<p class="small">Delete your portfolio and its settings? This cannot be undone.</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={removeBook}>Delete portfolio</button>
						<button class="btn small" type="button" onclick={() => show('main')}>Keep it</button>
					</div>

				{:else if view === 'delete-guest'}
					<p class="small">Delete the portfolio stored in this browser? This cannot be undone.</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={removeGuest}>Delete portfolio</button>
						<button class="btn small" type="button" onclick={() => show('main')}>Keep it</button>
					</div>

				{:else if view === 'delete-vault'}
					<p class="small">
						Delete everything stored for this account: the encrypted portfolio, its settings and its key. You will be
						signed out. This cannot be undone.
					</p>
					<div class="actions">
						<button class="btn danger small" type="button" disabled={busy} onclick={removeVault}>Delete account data</button>
						<button class="btn small" type="button" onclick={() => show('main')}>Keep it</button>
					</div>
				{/if}

				{#if error}<p class="notice alert small" role="alert">{error}</p>{/if}
				{#if done}<p class="notice ok small" role="status">{done}</p>{/if}
				{#if account || locked}
					<button class="btn small" type="button" disabled={busy} onclick={out}>Sign out</button>
				{/if}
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

	.panel form {
		display: grid;
		gap: var(--space-3);
		justify-items: start;
		width: 100%;
	}

	.panel .field {
		width: 100%;
	}

	@media (min-width: 40rem) {
		.panel {
			right: 0;
			left: auto;
		}
	}
</style>
