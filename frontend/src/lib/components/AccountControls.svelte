<script>
	// The account's security and lifecycle controls: the second factor (an authenticator app,
	// enrolled with a QR code and confirmed with its first code), signing out of every device,
	// and deleting the account after typing the confirmation word. A sandbox has no email to
	// protect, so it is offered only the deletion.
	import { goto } from '$app/navigation';
	import { isSandbox, listFactors, startEnrollment, confirmEnrollment, removeFactor } from '$lib/auth.svelte.js';
	import { DELETE_CONFIRMATION, deleteAccount, signOutEverywhere, messagesOf } from '$lib/account.svelte.js';
	import { onMount } from 'svelte';

	let sandbox = $derived(isSandbox());

	/** The verified authenticator apps; null until they are read. */
	let factors = $state(null);
	/** `{factorId, qrCode, secret}` while an enrollment awaits its first code. */
	let enrollment = $state(null);
	let code = $state('');
	let removing = $state(false);
	let confirmation = $state('');
	let busy = $state(null);
	let error = $state(null);
	let done = $state(null);

	async function loadFactors() {
		try {
			factors = await listFactors();
		} catch (e) {
			factors = [];
			error = messagesOf(e).join(' ');
		}
	}

	onMount(() => {
		if (!isSandbox()) loadFactors();
	});

	/** Runs `action` as the step named `name`, reporting its failure; resolves to whether it succeeded. */
	async function run(name, action) {
		busy = name;
		error = null;
		done = null;
		try {
			await action();
			return true;
		} catch (e) {
			error = messagesOf(e).join(' ');
			return false;
		} finally {
			busy = null;
		}
	}

	async function begin() {
		await run('enroll', async () => {
			enrollment = await startEnrollment();
			code = '';
		});
	}

	async function confirm() {
		const ok = await run('confirm', async () => {
			await confirmEnrollment(enrollment.factorId, code);
			enrollment = null;
			code = '';
			await loadFactors();
		});
		if (ok) done = 'The authenticator app is on. Sign-in now asks for its code.';
	}

	async function cancelEnrollment() {
		const pending = enrollment;
		enrollment = null;
		code = '';
		// An unconfirmed factor is not a second factor; it is dropped so a new enrollment starts clean.
		if (pending) await removeFactor(pending.factorId).catch(() => {});
	}

	async function remove(id) {
		const ok = await run('remove', async () => {
			await removeFactor(id);
			removing = false;
			await loadFactors();
		});
		if (ok) done = 'The authenticator app was removed.';
	}

	async function everywhere() {
		if (await run('everywhere', signOutEverywhere)) goto('/');
	}

	async function erase() {
		if (await run('delete', deleteAccount)) goto('/');
	}
</script>

<section class="section" aria-labelledby="account-h" id="account-h-section">
	<h2 id="account-h">Account</h2>

	{#if !sandbox}
		<div class="card stack" aria-labelledby="mfa-h">
			<h3 id="mfa-h">Second factor</h3>
			{#if factors === null}
				<p class="muted">Loading…</p>
			{:else if enrollment}
				<p>
					Scan this code with an authenticator app, then enter the 6-digit code it shows. If you cannot scan it, type
					the key into the app instead.
				</p>
				<img class="qr" src={enrollment.qrCode} alt="QR code to add this account to an authenticator app" width="180" height="180" />
				<p class="small">Key: <code>{enrollment.secret}</code></p>
				<form
					class="stack"
					onsubmit={(e) => {
						e.preventDefault();
						confirm();
					}}
				>
					<div class="field narrow">
						<label for="enroll-code">Code from the app</label>
						<input id="enroll-code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]*" required bind:value={code} />
					</div>
					<div class="actions">
						<button class="btn primary" type="submit" disabled={busy !== null || code.trim().length !== 6}>
							{busy === 'confirm' ? 'Checking…' : 'Turn on'}
						</button>
						<button class="btn" type="button" disabled={busy !== null} onclick={cancelEnrollment}>Cancel</button>
					</div>
				</form>
			{:else if factors.length > 0}
				<p>An authenticator app protects this account: signing in asks for its code.</p>
				{#if removing}
					<p class="small">Remove the authenticator app? Signing in will need only the password.</p>
					<div class="actions">
						<button class="btn danger" type="button" disabled={busy !== null} onclick={() => remove(factors[0].id)}>
							{busy === 'remove' ? 'Removing…' : 'Remove'}
						</button>
						<button class="btn" type="button" disabled={busy !== null} onclick={() => (removing = false)}>Keep it</button>
					</div>
				{:else}
					<div class="actions">
						<button class="btn" type="button" onclick={() => (removing = true)}>Remove the authenticator app</button>
					</div>
				{/if}
			{:else}
				<p>Add an authenticator app so that a password alone does not open your portfolio.</p>
				<div class="actions">
					<button class="btn" type="button" disabled={busy !== null} onclick={begin}>
						{busy === 'enroll' ? 'Preparing…' : 'Set up an authenticator app'}
					</button>
				</div>
			{/if}
		</div>

		<div class="card stack" aria-labelledby="out-h">
			<h3 id="out-h">Sign out everywhere</h3>
			<p>Ends the session on every device, this one included.</p>
			<div class="actions">
				<button class="btn" type="button" disabled={busy !== null} onclick={everywhere}>
					{busy === 'everywhere' ? 'Signing out…' : 'Sign out everywhere'}
				</button>
			</div>
		</div>
	{/if}

	<div class="card stack" aria-labelledby="del-h">
		<h3 id="del-h">Delete account</h3>
		<p>
			Deletes the account with its portfolio, settings, conversations and activity record, right away. This cannot be
			undone.
		</p>
		<form
			class="stack"
			onsubmit={(e) => {
				e.preventDefault();
				erase();
			}}
		>
			<div class="field narrow">
				<label for="delete-confirm">Type {DELETE_CONFIRMATION} to confirm</label>
				<input id="delete-confirm" type="text" autocomplete="off" spellcheck="false" bind:value={confirmation} />
			</div>
			<div class="actions">
				<button class="btn danger" type="submit" disabled={busy !== null || confirmation !== DELETE_CONFIRMATION}>
					{busy === 'delete' ? 'Deleting…' : 'Delete account'}
				</button>
			</div>
		</form>
	</div>

	{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	{#if done}<p class="notice ok" role="status">{done}</p>{/if}
</section>

<style>
	.stack {
		display: grid;
		gap: var(--space-3);
		justify-items: start;
	}

	.card.stack {
		margin-bottom: var(--space-4);
	}

	h3 {
		font-size: var(--step-0);
	}

	.qr {
		background: #fff;
		padding: var(--space-2);
		border-radius: var(--radius);
	}

	.narrow {
		max-width: 16rem;
	}
</style>
