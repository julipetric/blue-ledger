<script>
	// One plan rule on a horizontal scale: the actual value as a marker, the rule's bounds as
	// zones. A cap shades everything above it; a target range shades the range; an amount band
	// shades below the floor, the band and above the cap. Values come from /api/drift.
	import { pct, money } from '$lib/format.js';

	// `lens` is the planning lens entry; amount bands are valued in it.
	let { rule, lens } = $props();

	let model = $derived.by(() => {
		const r = rule;
		if (r.kind === 'amount_band') {
			const max = Math.max(r.cap * 1.3, r.actual * 1.1);
			return {
				max,
				actual: r.actual,
				fmt: (v) => money(v, lens),
				zones: [
					{ from: 0, to: r.floor, cls: 'low' },
					{ from: r.floor, to: r.cap, cls: 'in' },
					{ from: r.cap, to: max, cls: 'high' }
				],
				marks: [r.floor, r.cap]
			};
		}
		const bound = r.kind === 'max_pct' ? r.threshold_pct : r.target_high;
		const max = Math.ceil((Math.max(bound * 1.6, r.actual_pct * 1.15) / 5)) * 5;
		const zones =
			r.kind === 'max_pct'
				? [
						{ from: 0, to: r.threshold_pct, cls: 'in' },
						{ from: r.threshold_pct, to: max, cls: 'high' }
					]
				: [{ from: r.target_low, to: r.target_high, cls: 'target' }];
		return {
			max,
			actual: r.actual_pct,
			fmt: (v) => pct(v, v % 1 === 0 ? 0 : 1),
			zones,
			marks: r.kind === 'max_pct' ? [r.threshold_pct] : [r.target_low, r.target_high]
		};
	});

	const at = (v) => `${Math.min(100, (v / model.max) * 100)}%`;
</script>

<div class="scale" aria-hidden="true">
	<div class="lane">
		<div class="zones">
			{#each model.zones as z}
				<span class="zone {z.cls}" style="left: {at(z.from)}; width: calc({at(z.to)} - {at(z.from)})"></span>
			{/each}
		</div>
		<span class="marker" class:breach={rule.state === 'alert' || rule.state === 'warn'} style="left: {at(model.actual)}">
			<span class="value">{model.fmt(model.actual)}</span>
		</span>
	</div>
	<div class="ticks">
		<span style="left: 0">{model.fmt(0)}</span>
		{#each model.marks as m}
			<span style="left: {at(m)}">{model.fmt(m)}</span>
		{/each}
	</div>
</div>

<style>
	.scale {
		padding-top: 1.75rem;
	}

	/* A round track; the zones are clipped to it and the marker stands proud of it. */
	.lane {
		position: relative;
		height: 0.875rem;
		border-radius: 999px;
		background: var(--band);
		box-shadow: inset 0 0 0 1px var(--rule);
	}

	.zones {
		position: absolute;
		inset: 0;
		overflow: hidden;
		border-radius: 999px;
	}

	.zone {
		position: absolute;
		top: 0;
		bottom: 0;
	}

	.zone.in {
		background: color-mix(in srgb, var(--green) 38%, transparent);
	}

	.zone.target {
		background: color-mix(in srgb, var(--accent) 38%, transparent);
		box-shadow: inset 2px 0 0 var(--accent), inset -2px 0 0 var(--accent);
	}

	.zone.low {
		background: color-mix(in srgb, var(--amber) 38%, transparent);
	}

	.zone.high {
		background: color-mix(in srgb, var(--red) 38%, transparent);
	}

	/* The actual value: an ink bar ringed in the sheet colour so it separates from any zone. */
	.marker {
		position: absolute;
		top: -0.375rem;
		bottom: -0.375rem;
		width: 5px;
		margin-left: -2.5px;
		background: var(--ink);
		border-radius: 3px;
		box-shadow: 0 0 0 2px var(--sheet);
	}

	.marker.breach {
		background: var(--red);
	}

	.value {
		position: absolute;
		bottom: calc(100% + 0.25rem);
		left: 50%;
		transform: translateX(-50%);
		font-size: var(--step--1);
		font-weight: 650;
		white-space: nowrap;
	}

	.ticks {
		position: relative;
		height: 1.4rem;
		margin-top: 0.5rem;
		font-size: var(--step--1);
		color: var(--ink-soft);
	}

	.ticks span {
		position: absolute;
		transform: translateX(-50%);
		white-space: nowrap;
	}

	.ticks span:first-child {
		transform: none;
	}
</style>
