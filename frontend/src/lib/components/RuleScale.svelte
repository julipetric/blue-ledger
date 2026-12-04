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
		{#each model.zones as z}
			<span class="zone {z.cls}" style="left: {at(z.from)}; width: calc({at(z.to)} - {at(z.from)})"></span>
		{/each}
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
		padding-top: 1.6rem;
	}

	.lane {
		position: relative;
		height: 0.6rem;
		background: var(--rule);
		border-radius: 2px;
	}

	.zone {
		position: absolute;
		top: 0;
		bottom: 0;
	}

	.zone.in {
		background: color-mix(in srgb, var(--green) 28%, transparent);
		box-shadow: inset 0 -2px 0 var(--green);
	}

	.zone.target {
		background: color-mix(in srgb, var(--accent) 28%, transparent);
		box-shadow: inset 0 -2px 0 var(--accent);
	}

	.zone.low {
		background: color-mix(in srgb, var(--amber) 28%, transparent);
		box-shadow: inset 0 -2px 0 var(--amber);
	}

	.zone.high {
		background: color-mix(in srgb, var(--red) 28%, transparent);
		box-shadow: inset 0 -2px 0 var(--red);
	}

	.marker {
		position: absolute;
		top: -0.45rem;
		bottom: -0.45rem;
		width: 3px;
		margin-left: -1.5px;
		background: var(--ink);
		border-radius: 1px;
	}

	.marker.breach {
		background: var(--red);
	}

	.value {
		position: absolute;
		bottom: calc(100% + 0.15rem);
		left: 50%;
		transform: translateX(-50%);
		font-size: var(--step--1);
		font-weight: 650;
		white-space: nowrap;
	}

	.ticks {
		position: relative;
		height: 1.4rem;
		margin-top: 0.35rem;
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
