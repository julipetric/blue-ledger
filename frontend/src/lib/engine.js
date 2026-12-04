// Main-thread handle to the in-browser Python engine (engine.worker.js).
//
//   import { engine } from '$lib/engine.js';
//   await engine.ready((stage) => ...);          // boots once; "Loading Python", "Loading the ledger engine"
//   const result = await engine.call('views', { journal, document });
//
// The worker is created on first use, so pages that never call the engine do not download it.
// A failed call rejects with an EngineError carrying the Python message (and `errors` when the
// engine answered `{ok: false, errors}`).

export class EngineError extends Error {
	/** @param {string} message @param {string[]} [errors] */
	constructor(message, errors = []) {
		super(message);
		this.name = 'EngineError';
		this.errors = errors;
	}
}

let worker = null;
let nextId = 1;
/** @type {Map<number, {resolve: Function, reject: Function}>} */
const pending = new Map();
/** @type {Set<(stage: string) => void>} */
const listeners = new Set();
let lastStage = null;
/** @type {Promise<void> | null} */
let booted = null;

function start() {
	worker = new Worker(new URL('./engine.worker.js', import.meta.url), { type: 'module' });
	worker.onmessage = ({ data }) => {
		if (data.type === 'progress') {
			lastStage = data.stage;
			for (const listener of listeners) listener(data.stage);
			return;
		}
		const entry = pending.get(data.id);
		if (!entry) return;
		pending.delete(data.id);
		if (data.ok) entry.resolve(data.result);
		else entry.reject(new EngineError(data.message, data.errors));
	};
	worker.onerror = (event) => {
		const error = new EngineError(event.message || 'The engine worker failed');
		for (const entry of pending.values()) entry.reject(error);
		pending.clear();
		worker = null;
		booted = null;
	};
}

function send(message) {
	if (!worker) start();
	return new Promise((resolve, reject) => {
		const id = nextId++;
		pending.set(id, { resolve, reject });
		worker.postMessage({ id, ...message });
	});
}

export const engine = {
	/**
	 * Boots the engine (idempotent: concurrent and later callers share one boot).
	 * @param {(stage: string) => void} [onProgress] called with each stage, starting with the current one
	 * @returns {Promise<void>}
	 */
	ready(onProgress) {
		if (onProgress) {
			listeners.add(onProgress);
			if (lastStage) onProgress(lastStage);
		}
		booted ??= send({ type: 'init' }).then(
			() => undefined,
			(error) => {
				// A failed boot may be retried by the next caller.
				booted = null;
				throw error;
			}
		);
		const done = () => onProgress && listeners.delete(onProgress);
		booted.then(done, done);
		return booted;
	},

	/**
	 * Calls an engine function by name; arguments and result are JSON.
	 * @param {string} name
	 * @param {unknown} [args]
	 * @returns {Promise<any>}
	 */
	call(name, args = {}) {
		return send({ type: 'call', name, args });
	},

	/** Stops the worker and drops the in-memory engine state; the next call boots again. */
	terminate() {
		worker?.terminate();
		const error = new EngineError('The engine was stopped');
		for (const entry of pending.values()) entry.reject(error);
		pending.clear();
		worker = null;
		booted = null;
		lastStage = null;
	}
};
