#!/usr/bin/env node
// Prepares a git worktree for work: copies the git-ignored local files from the main
// checkout and installs the Python and frontend dependencies.
//
// Orca runs it as the setup hook (see orca.yaml); it can also be run by hand:
//   node scripts/setup-worktree.mjs
//
// Environment (exported by Orca, both optional):
//   ORCA_WORKTREE_PATH  worktree to prepare. Defaults to the current directory.
//   ORCA_ROOT_PATH      main checkout, the source of the local files.
//
// Idempotent: a local file that already exists is never overwritten, installs always run.
// The pre-commit hook lives in the repository's shared hooks directory, so it needs no
// per-worktree installation.

import { spawnSync } from 'node:child_process';
import { copyFileSync, existsSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';

const IS_WINDOWS = process.platform === 'win32';

// Git-ignored files the project needs at runtime or in review: the privacy denylist, the
// local agent notes, the linked Vercel project, and local environment variables.
const LOCAL_FILES = ['.privacy-denylist', 'CLAUDE.local.md', '.env.local', '.vercel/project.json'];

const worktree = resolve(process.env.ORCA_WORKTREE_PATH ?? process.cwd());
const mainCheckout = process.env.ORCA_ROOT_PATH ? resolve(process.env.ORCA_ROOT_PATH) : null;
const source = mainCheckout && mainCheckout !== worktree ? mainCheckout : null;

function copyLocalFiles() {
  if (!source) {
    console.log('No separate main checkout: skipping local files.');
    return;
  }
  for (const file of LOCAL_FILES) {
    const from = join(source, file);
    const to = join(worktree, file);
    if (!existsSync(from) || existsSync(to)) continue;
    mkdirSync(dirname(to), { recursive: true });
    copyFileSync(from, to);
    console.log(`Copied ${file}`);
  }
}

function run(label, command, args, cwd) {
  console.log(`${label}: ${command} ${args.join(' ')}`);
  const result = spawnSync(command, args, { cwd, stdio: 'inherit', shell: IS_WINDOWS });
  if (result.status !== 0) {
    console.error(`${label} failed (exit ${result.status}).`);
    process.exitCode = 1;
  }
}

copyLocalFiles();
run('Python dependencies', 'uv', ['sync'], worktree);
run('Frontend dependencies', 'npm', ['ci'], join(worktree, 'frontend'));
