// Module worker that hosts the Python engine (Pyodide + beancount + scripts/).
//
// Everything is loaded from the site's own /engine/ directory (see scripts/engine-assets.mjs).
// Messages in:   {id, type: 'init'} | {id, type: 'call', name, args}
// Messages out:  {type: 'progress', stage} | {id, ok: true, result} | {id, ok: false, message, errors?}
//
// The worker never talks to the network after boot: fetch, XMLHttpRequest and WebSocket are
// replaced so that the plain book can only be read, never sent, by anything running here.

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

function lockNetwork() {
	const reject = () => {
		throw new Error('The engine has no network access');
	};
	const nativeFetch = self.fetch.bind(self);
	self.fetch = (input, init) => {
		const url = new URL(input instanceof Request ? input.url : String(input), self.location.href);
		if (!url.href.startsWith(BASE)) return Promise.reject(new Error('The engine has no network access'));
		return nativeFetch(input, init);
	};
	self.XMLHttpRequest = function () {
		reject();
	};
	self.WebSocket = function () {
		reject();
	};
	self.EventSource = function () {
		reject();
	};
}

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
	lockNetwork();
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
