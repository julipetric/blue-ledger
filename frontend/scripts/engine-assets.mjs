// Assembles frontend/static/engine/, the self-hosted runtime of the in-browser engine:
//
//   pyodide core + wheels   pinned in engine-manifest.json and verified against SHA-256
//   app/scripts/*.py        the Python modules the engine imports, copied from ../scripts
//   app/demo/...            the demo book and defaults those modules read
//   engine-files.json       what the worker loads: wheel files and the files to mount
//
// Downloads are cached in frontend/.engine-cache/. Re-running is cheap: files that already
// match the manifest are not fetched again.

import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const frontend = path.resolve(here, '..');
const repo = path.resolve(frontend, '..');
const out = path.join(frontend, 'static', 'engine');
const cache = path.join(frontend, '.engine-cache');
const manifest = JSON.parse(fs.readFileSync(path.join(frontend, 'engine-manifest.json'), 'utf8'));

// --- What the engine ships -------------------------------------------------------------------

/** Modules the engine starts from; the shipped set is their import closure within `scripts/`. */
const ENTRY_MODULES = ['vault', 'views'];
/** Modules to ship even though no import reaches them. */
const EXTRA_MODULES = [];
/** Modules that are command-line tools and never part of the engine. */
const CLI_ONLY = new Set([
	'ask_portfolio',
	'check',
	'export_static',
	'fetch_prices',
	'generate_demo',
	'lens_check',
	'privacy_guard',
	'seed_history',
	'snapshot',
	'sync_contributions'
]);
/** Files under demo/ that the engine reads, as paths or directory prefixes relative to demo/. */
const DEMO_FILES = [
	'ledger',
	'prices',
	'lenses.yaml',
	'plan.yaml',
	'buckets.yaml',
	'pricing.yaml',
	'check.yaml',
	'contributions.csv'
];

// --- Helpers ---------------------------------------------------------------------------------

const sha256 = (buf) => createHash('sha256').update(buf).digest('hex');

function write(rel, data) {
	const file = path.join(out, rel);
	fs.mkdirSync(path.dirname(file), { recursive: true });
	fs.writeFileSync(file, data);
}

async function obtain(entry) {
	if (entry.from) {
		const source = path.join(frontend, 'node_modules', entry.from);
		if (!fs.existsSync(source)) throw new Error(`${entry.file}: ${source} is missing (run npm ci)`);
		return fs.readFileSync(source);
	}
	const cached = path.join(cache, entry.sha256);
	if (fs.existsSync(cached)) {
		const buf = fs.readFileSync(cached);
		if (sha256(buf) === entry.sha256) return buf;
	}
	const res = await fetch(entry.url);
	if (!res.ok) throw new Error(`${entry.file}: ${entry.url} answered ${res.status}`);
	const buf = Buffer.from(await res.arrayBuffer());
	// The cache is keyed by the pinned hash and only ever receives verified bytes.
	if (sha256(buf) === entry.sha256) {
		fs.mkdirSync(cache, { recursive: true });
		fs.writeFileSync(cached, buf);
	}
	return buf;
}

/** Names of `scripts` modules imported by `source`; `topLevelOnly` ignores imports inside blocks. */
function pythonImports(source, topLevelOnly = false) {
	const lead = topLevelOnly ? '' : String.raw`[ \t]*`;
	const found = new Set();
	const multi = new RegExp(String.raw`^${lead}from\s+scripts\s+import\s+\(?([^)\n]+(?:\n[^)\n]+)*?)\)?\s*$`, 'gm');
	for (const m of source.matchAll(multi)) {
		for (const name of m[1].split(',')) found.add(name.trim().split(/\s+/)[0]);
	}
	for (const m of source.matchAll(new RegExp(String.raw`^${lead}from\s+scripts\.(\w+)\s+import`, 'gm'))) found.add(m[1]);
	for (const m of source.matchAll(new RegExp(String.raw`^${lead}import\s+scripts\.(\w+)`, 'gm'))) found.add(m[1]);
	found.delete('');
	return found;
}

function engineModules() {
	const scripts = path.join(repo, 'scripts');
	const exists = (name) => fs.existsSync(path.join(scripts, `${name}.py`));
	const queue = [...ENTRY_MODULES, ...EXTRA_MODULES].filter(exists);
	if (!queue.length) throw new Error('no engine entry module found in scripts/');
	const seen = new Set();
	while (queue.length) {
		const name = queue.pop();
		if (seen.has(name)) continue;
		seen.add(name);
		const source = fs.readFileSync(path.join(scripts, `${name}.py`), 'utf8');
		for (const dep of pythonImports(source)) {
			if (!exists(dep)) continue;
			// A CLI-only module may be imported inside a function (the engine never runs that
			// path); a module-level import of one would break the engine, so it is an error.
			if (CLI_ONLY.has(dep)) {
				if (pythonImports(source, true).has(dep)) {
					throw new Error(`scripts/${name}.py imports the CLI-only module scripts/${dep}.py at module level`);
				}
				continue;
			}
			queue.push(dep);
		}
	}
	return [...seen].sort();
}

function walk(dir) {
	return fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => {
		const p = path.join(dir, e.name);
		return e.isDirectory() ? walk(p) : [p];
	});
}

// --- Build -----------------------------------------------------------------------------------

fs.rmSync(out, { recursive: true, force: true });
const wheels = [];
for (const entry of manifest.files) {
	const buf = await obtain(entry);
	const actual = sha256(buf);
	if (actual !== entry.sha256) {
		throw new Error(`${entry.file}: SHA-256 mismatch (expected ${entry.sha256}, got ${actual})`);
	}
	write(entry.file, buf);
	if (entry.file.startsWith('wheels/')) wheels.push(entry.file);
}

const files = [];
const modules = ['__init__', ...engineModules().filter((m) => m !== '__init__')];
for (const name of modules) {
	const rel = `app/scripts/${name}.py`;
	write(rel, fs.readFileSync(path.join(repo, 'scripts', `${name}.py`)));
	files.push(rel);
}
for (const item of DEMO_FILES) {
	const source = path.join(repo, 'demo', item);
	if (!fs.existsSync(source)) throw new Error(`demo/${item} is missing`);
	const list = fs.statSync(source).isDirectory() ? walk(source) : [source];
	for (const file of list) {
		const rel = `app/demo/${path.relative(path.join(repo, 'demo'), file).split(path.sep).join('/')}`;
		write(rel, fs.readFileSync(file));
		files.push(rel);
	}
}

// Wheels load in this order: dependencies first.
const order = ['six', 'python_dateutil', 'pyyaml', 'regex', 'click', 'beancount', 'tatsu_lts', 'beanquery'];
const rank = (w) => {
	const i = order.findIndex((n) => path.basename(w).toLowerCase().startsWith(n));
	return i < 0 ? order.length : i;
};
wheels.sort((a, b) => rank(a) - rank(b));

write('engine-files.json', JSON.stringify({ pyodide: manifest.pyodide, wheels, files }, null, 2) + '\n');
console.log(`engine assets: ${manifest.files.length} pinned files, ${modules.length} modules, ${files.length} mounted files -> static/engine/`);
