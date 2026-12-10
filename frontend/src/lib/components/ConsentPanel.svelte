<script>
	// The consent screen of the assistant: what is sent to Anthropic to answer, and the button
	// that turns the assistant on with the current consent text. Used wherever the assistant can
	// be switched on, so the text people agree to is the same everywhere.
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

<section class="consent card" aria-labelledby="consent-h">
	<svelte:element this={`h${level}`} id="consent-h">Turn on the assistant</svelte:element>
	<p>
		To answer, the assistant sends your messages and the portfolio data it reads to Anthropic. These are the kinds of data
		that can be sent:
	</p>
	<ul aria-label="Data that can be sent">
		{#each auth.assistantCategories as label (label)}<li>{label}</li>{/each}
	</ul>
	{#if showPrivacyLink}<p><a href="/privacy">Privacy and data</a></p>{/if}
	{#if error}<p class="notice alert" role="alert">{error}</p>{/if}
	<div class="actions">
		<button class="btn primary" type="button" disabled={turningOn || auth.consentVersion === null} onclick={turnOn}>
			Turn on the assistant
		</button>
	</div>
</section>

<style>
	.consent {
		display: grid;
		gap: var(--space-3);
		max-width: 40rem;
		margin-top: var(--space-5);
		padding: var(--space-4) var(--space-5);
	}

	.consent ul {
		display: grid;
		gap: var(--space-1);
		margin: 0;
		padding-left: var(--space-5);
		color: var(--ink-soft);
	}
</style>
