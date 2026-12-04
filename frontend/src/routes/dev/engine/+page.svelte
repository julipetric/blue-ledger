<script>
	import { engine } from '$lib/engine.js';

	const journal = `option "operating_currency" "USD"
2026-01-01 open Assets:Cash USD
2026-01-01 open Equity:Opening USD
2026-01-02 *  "Opening"
  Assets:Cash     100.00 USD
  Equity:Opening
`;

	let stages = $state([]);
	let status = $state('idle');
	let result = $state(null);
	let bootMs = $state(null);
	let loadMs = $state(null);
	let failure = $state('');

	async function run() {
		status = 'booting';
		stages = [];
		failure = '';
		const t0 = performance.now();
		try {
			await engine.ready((stage) => stages.push(`${stage} (${Math.round(performance.now() - t0)} ms)`));
			bootMs = Math.round(performance.now() - t0);
			status = 'loading';
			const t1 = performance.now();
			result = await engine.call('_selftest', { journal });
			loadMs = Math.round(performance.now() - t1);
			status = 'done';
		} catch (e) {
			failure = e.message;
			status = 'failed';
		}
	}
</script>

<main>
	<h1>Engine check (dev only)</h1>
	<button data-testid="run" onclick={run} disabled={status === 'booting' || status === 'loading'}>Boot and load a tiny book</button>
	<p data-testid="status">{status}</p>
	<ol>
		{#each stages as stage}<li>{stage}</li>{/each}
	</ol>
	{#if bootMs !== null}<p data-testid="boot-ms">boot {bootMs} ms</p>{/if}
	{#if loadMs !== null}<p data-testid="load-ms">load_string {loadMs} ms</p>{/if}
	{#if result}<pre data-testid="result">{JSON.stringify(result)}</pre>{/if}
	{#if failure}<pre data-testid="failure">{failure}</pre>{/if}
</main>
