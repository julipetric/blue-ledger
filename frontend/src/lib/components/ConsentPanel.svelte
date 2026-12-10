<script>
	// The consent screen of the assistant: what is sent to Anthropic to answer, and the button
	// that turns the assistant on with the current consent text. Used wherever the assistant can
	// be switched on, so the text people agree to is the same everywhere.
	import { t } from '$lib/i18n.svelte.js';
	import { auth } from '$lib/auth.svelte.js';
	import { savePreferences, messagesOf } from '$lib/account.svelte.js';
	import { consentGiven } from '$lib/assistant.svelte.js';

	/** @type {{level?: 2 | 3, showPrivacyLink?: boolean, onTurnedOn?: () => void}} */
	let { level = 2, showPrivacyLink = true, onTurnedOn } = $props();

	let turningOn = $state(false);
	let error = $state('');

	async function turnOn() {
		turningOn = true;
		error = '';
		try {
			await savePreferences({ assistant_enabled: true, consent_version: auth.consentVersion });
			consentGiven();
			onTurnedOn?.();
		} catch (e) {
			error = messagesOf(e).join(' ');
		} finally {
			turningOn = false;
		}
	}
</script>

<section class="consent" aria-labelledby="consent-h">
	<svelte:element this={`h${level}`} id="consent-h">{t('assistant.consent.heading')}</svelte:element>
	<p>{t('assistant.consent.intro')}</p>
	<ul aria-label={t('assistant.consent.categories')}>
		{#each auth.assistantCategories as label (label)}<li>{label}</li>{/each}
	</ul>
	{#if showPrivacyLink}<p><a href="/privacy">{t('assistant.consent.privacy')}</a></p>{/if}
	{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	<div class="actions">
		<button class="btn primary" type="button" disabled={turningOn || auth.consentVersion === null} onclick={turnOn}>
			{t('assistant.consent.turnOn')}
		</button>
	</div>
</section>

<style>
	/* The consent text sits inside whatever panel the page gives it. */
	.consent {
		display: grid;
		gap: var(--space-3);
		max-width: 40rem;
	}

	/* The kinds of data that can be sent: one quiet row each, marked by an accent dot. */
	.consent ul {
		display: grid;
		gap: 0;
		margin: 0;
		padding: 0;
		list-style: none;
		border: var(--rule-width) solid var(--rule);
		border-radius: var(--radius-control);
		background: var(--band);
	}

	.consent li {
		display: flex;
		align-items: baseline;
		gap: var(--space-3);
		padding: var(--space-2) var(--space-4);
		color: var(--ink);
	}

	.consent li + li {
		border-top: var(--rule-width) solid var(--rule);
	}

	.consent li::before {
		content: '';
		flex: none;
		width: 0.45rem;
		height: 0.45rem;
		border-radius: 50%;
		background: var(--accent);
		transform: translateY(-0.1em);
	}
</style>
