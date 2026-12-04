// Module worker that hosts the Python engine (Pyodide + beancount + scripts/).
//
// Everything is loaded from the site's own /engine/ directory (see scripts/engine-assets.mjs).
// Messages in:   {id, type: 'init'} | {id, type: 'call', name, args}
// Messages out:  {type: 'progress', stage} | {id, ok: true, result} | {id, ok: false, message, errors?}
//
// The network lock (see lockNetwork) is installed before the runtime boots, so nothing that
// runs in this worker, boot included, can reach any address but the engine's own files.

const BASE = new URL('/engine/', self.location.origin).href;

/** Python side of the worker: the app tree on sys.path and the dispatcher for built-in calls. */
const BOOT_PY = `
import sys, os, json
sys.path.insert(0, "/app")
os.chdir("/app")

def _selftest(raw):
    from beancount import loader
    args = json.loads(raw)
    entries, errors, _ = loader.load_string(args["journal"])
    return json.dumps({"ok": True, "result": {
        "entries": len(entries),
        "errors": [str(e.message) for e in errors],
    }})
`;

let pyodide = null;
let booting = null;
let vault = null;

/**
 * Whether `target` names a file of the engine directory: same origin, path under `/engine/`,
 * no query string and no fragment (a query or fragment is the one place a request could carry
 * data to the origin's server).
 */
function isEnginePath(target) {
	let url;
	try {
		url = new URL(target, self.location.href);
	} catch {
		return false;
	}
	return url.origin === self.location.origin && url.href.startsWith(BASE) && url.search === '' && url.hash === '';
}

const NO_NETWORK = 'The engine has no network access';

/**
 * Replaces the browser's network entry points in this worker's global scope. What stays
 * possible: `fetch` and `importScripts` of the engine's own files, with GET or HEAD only. What
 * is refused: every other address, XMLHttpRequest, WebSocket, EventSource and
 * `navigator.sendBeacon`. The replacements are read-only and not configurable, so code in the
 * worker cannot put the originals back through the global object.
 *
 * This is a guard against code in the worker reaching the network by the usual APIs, not a
 * sandbox: the worker's Content-Security-Policy (`connect-src 'self'`, `worker-src 'self'`) is
 * what the browser enforces, and neither covers what a script that already runs here could
 * still try through APIs this lock does not name (for example nested workers or WebRTC).
 * The engine's Python and JavaScript are first-party code served from this origin.
 */
function lockNetwork() {
	const refuse = () => {
		throw new Error(NO_NETWORK);
	};
	const lock = (target, name, value) =>
		Object.defineProperty(target, name, { value, writable: false, configurable: false, enumerable: true });
	const nativeFetch = self.fetch.bind(self);
	lock(self, 'fetch', (input, init) => {
		const request = input instanceof Request ? input : null;
		const method = (init?.method ?? request?.method ?? 'GET').toUpperCase();
		const hasBody = init?.body != null || (request !== null && request.body !== null);
		if (!isEnginePath(request ? request.url : String(input)) || !['GET', 'HEAD'].includes(method) || hasBody) {
			return Promise.reject(new Error(NO_NETWORK));
		}
		return nativeFetch(input, init);
	});
	if (typeof self.importScripts === 'function') {
		const nativeImport = self.importScripts.bind(self);
		lock(self, 'importScripts', (...urls) => {
			if (!urls.every((u) => isEnginePath(String(u)))) refuse();
			return nativeImport(...urls);
		});
	}
	lock(self, 'XMLHttpRequest', function () {
		refuse();
	});
	lock(self, 'WebSocket', function () {
		refuse();
	});
	lock(self, 'EventSource', function () {
		refuse();
	});
	if (self.navigator && 'sendBeacon' in self.navigator) {
		// `sendBeacon` lives on the navigator's prototype; an own property on the instance shadows it.
		lock(self.navigator, 'sendBeacon', () => false);
	}
}

lockNetwork();

async function boot() {
	const progress = (stage) => self.postMessage({ type: 'progress', stage });
	progress('Loading Python');
	const manifest = await (await fetch(BASE + 'engine-files.json')).json();
	// The URL is built at run time so the bundler leaves the module alone.
	const { loadPyodide } = await import(/* @vite-ignore */ BASE + 'pyodide.mjs');
	pyodide = await loadPyodide({ indexURL: BASE });

	progress('Loading the ledger engine');
	await pyodide.loadPackage(manifest.wheels.map((w) => BASE + w));
	const files = await Promise.all(
		manifest.files.map(async (rel) => {
			const res = await fetch(BASE + rel);
			if (!res.ok) throw new Error(`Engine file ${rel} answered ${res.status}`);
			return [rel, new Uint8Array(await res.arrayBuffer())];
		})
	);
	for (const [rel, bytes] of files) {
		const target = '/' + rel;
		pyodide.FS.mkdirTree(target.slice(0, target.lastIndexOf('/')));
		pyodide.FS.writeFile(target, bytes);
	}
	await pyodide.runPythonAsync(BOOT_PY);
	progress('Ready');
}

function ensureBooted() {
	booting ??= boot().catch((error) => {
		booting = null;
		throw error;
	});
	return booting;
}

/** `vault` is imported on first use: booting the runtime must not depend on the engine API. */
function getVault() {
	vault ??= pyodide.pyimport('scripts.vault');
	return vault;
}

async function call(name, args) {
	await ensureBooted();
	const json = JSON.stringify(args ?? {});
	const raw =
		name === '_selftest'
			? pyodide.globals.get('_selftest')(json)
			: getVault().call(name, json);
	return JSON.parse(raw);
}

/** Last line of a Python traceback: the exception itself. */
function pythonMessage(error) {
	const lines = String(error?.message ?? error).trim().split('\n');
	return lines[lines.length - 1];
}

self.onmessage = async ({ data }) => {
	const { id, type } = data;
	try {
		if (type === 'init') {
			await ensureBooted();
			self.postMessage({ id, ok: true, result: null });
			return;
		}
		const reply = await call(data.name, data.args);
		if (reply.ok) self.postMessage({ id, ok: true, result: reply.result });
		else {
			const errors = reply.errors ?? [];
			self.postMessage({ id, ok: false, message: errors.join('; ') || 'The engine rejected the call', errors });
		}
	} catch (error) {
		self.postMessage({ id, ok: false, message: pythonMessage(error) });
	}
};
