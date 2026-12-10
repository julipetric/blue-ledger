<script>
	// The account's security controls: the second factor (an authenticator app, enrolled with a
	// QR code and confirmed with its first code) and signing out of every device. A sandbox has
	// no email to protect, so it is offered neither. Export and deletion are on Privacy & data.
	import { goto } from '$app/navigation';
	import { isSandbox, listFactors, startEnrollment, confirmEnrollment, removeFactor } from '$lib/auth.svelte.js';
	import { signOutEverywhere, messagesOf } from '$lib/account.svelte.js';
	import { onMount } from 'svelte';
	import { t, tm } from '$lib/i18n.svelte.js';

	// Marks where a link goes inside a translated sentence, so each language orders the link itself.
	const LINK = '\u0000';

	let sandbox = $derived(isSandbox());
	let exportParts = $derived(t('account.controls.exportDelete', { link: LINK }).split(LINK));

	/** The verified authenticator apps; null until they are read. */
	let factors = $state(null);
	/** `{factorId, qrCode, secret}` while an enrollment awaits its first code. */
	let enrollment = $state(null);
	let code = $state('');
	let removing = $state(false);
	let busy = $state(null);
	/** Raw messages of the failed step: catalog keys or server text. */
	let error = $state(null);
	/** Catalog key of the confirmation shown after a step. */
	let done = $state(null);

	async function loadFactors() {
		try {
			factors = await listFactors();
		} catch (e) {
			factors = [];
			error = messagesOf(e);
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
			error = messagesOf(e);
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
		if (ok) done = 'account.controls.enabled';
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
		if (ok) done = 'account.controls.removed';
	}

	async function everywhere() {
		if (await run('everywhere', signOutEverywhere)) goto('/');
	}
</script>

<section class="panel account" aria-labelledby="account-h" id="account-h-section">
	<h2 id="account-h">{t('account.controls.title')}</h2>

	{#if !sandbox}
		<div class="block" role="group" aria-labelledby="mfa-h">
			<h3 id="mfa-h">{t('account.controls.mfa')}</h3>
			{#if factors === null}
				<p class="muted">{t('account.controls.loading')}</p>
			{:else if enrollment}
				<p>{t('account.controls.scan')}</p>
				<img class="qr" src={enrollment.qrCode} alt={t('account.controls.qrAlt')} width="180" height="180" />
				<p class="small">{t('account.controls.key')} <code>{enrollment.secret}</code></p>
				<form
					onsubmit={(e) => {
						e.preventDefault();
						confirm();
					}}
				>
					<div class="field narrow">
						<label for="enroll-code">{t('account.controls.code')}</label>
						<input id="enroll-code" class="code" type="text" inputmode="numeric" autocomplete="one-time-code" maxlength="6" pattern="[0-9]*" required bind:value={code} />
					</div>
					<div class="actions">
						<button class="btn primary" type="submit" disabled={busy !== null || code.trim().length !== 6}>
							{busy === 'confirm' ? t('account.controls.checking') : t('account.controls.turnOn')}
						</button>
						<button class="btn" type="button" disabled={busy !== null} onclick={cancelEnrollment}>{t('account.controls.cancel')}</button>
					</div>
				</form>
			{:else if factors.length > 0}
				<p>{t('account.controls.protected')}</p>
				{#if removing}
					<p class="small">{t('account.controls.removeConfirm')}</p>
					<div class="actions">
						<button class="btn danger" type="button" disabled={busy !== null} onclick={() => remove(factors[0].id)}>
							{busy === 'remove' ? t('account.controls.removing') : t('account.controls.remove')}
						</button>
						<button class="btn" type="button" disabled={busy !== null} onclick={() => (removing = false)}>{t('account.controls.keepIt')}</button>
					</div>
				{:else}
					<div class="actions">
						<button class="btn" type="button" onclick={() => (removing = true)}>{t('account.controls.removeApp')}</button>
					</div>
				{/if}
			{:else}
				<p>{t('account.controls.addPrompt')}</p>
				<div class="actions">
					<button class="btn" type="button" disabled={busy !== null} onclick={begin}>
						{busy === 'enroll' ? t('account.controls.preparing') : t('account.controls.setUp')}
					</button>
				</div>
			{/if}
		</div>

		<div class="block" role="group" aria-labelledby="out-h">
			<h3 id="out-h">{t('account.controls.outTitle')}</h3>
			<p>{t('account.controls.outText')}</p>
			<div class="actions">
				<button class="btn" type="button" disabled={busy !== null} onclick={everywhere}>
					{busy === 'everywhere' ? t('account.controls.signingOut') : t('account.controls.outTitle')}
				</button>
			</div>
		</div>
	{/if}

	<p class="muted foot">{exportParts[0]}<a href="/privacy">{t('account.controls.exportDeleteLink')}</a>{exportParts[1]}</p>

	{#if error}<p class="notice alert" role="alert">{error.map((m) => tm(m)).join(' ')}</p>{/if}
	{#if done}<p class="notice ok" role="status">{t(done)}</p>{/if}
</section>

<style>
	.account {
		display: grid;
		gap: var(--space-4);
	}

	.account h2 {
		margin: 0;
	}

	/* Each control is a block of the panel, set off from the one above by a hairline. */
	.block {
		display: grid;
		gap: var(--space-3);
		justify-items: start;
		padding-top: var(--space-4);
		border-top: var(--rule-width) solid var(--rule);
	}

	.block form {
		display: grid;
		gap: var(--space-3);
		justify-items: start;
	}

	h3 {
		font-size: var(--step-0);
	}

	/* A QR code must stay dark on light in both themes, so its frame always takes the light
	   scheme's canvas. */
	.qr {
		padding: var(--space-2);
		border-radius: var(--radius-control);
		color-scheme: light;
		background: Canvas;
	}

	.narrow {
		width: 100%;
		max-width: 16rem;
	}

	.code {
		font-family: var(--font-figure);
		font-size: var(--step-1);
		letter-spacing: 0.3em;
	}

	.foot {
		padding-top: var(--space-4);
		border-top: var(--rule-width) solid var(--rule);
	}

	code {
		overflow-wrap: anywhere;
	}
</style>
