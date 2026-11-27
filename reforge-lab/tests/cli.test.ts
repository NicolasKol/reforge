/**
 * The exporter CLI on a fixture artifact tree in the system temp directory:
 * exit codes, what gets written, and that the inputs are never touched.
 */
import { existsSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, statSync, symlinkSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import type { DatasetIndex } from '../src/core/bundle.ts';
import { runExport } from '../tools/cli.ts';
import { makeTree, write, writeOverlay } from './fixture.ts';

interface Run {
  code: number;
  log: string[];
  warn: string[];
  error: string[];
}

function run(argv: string[]): Run {
  const log: string[] = [];
  const warn: string[] = [];
  const error: string[] = [];
  const code = runExport(argv, { log: (m) => log.push(m), warn: (m) => warn.push(m), error: (m) => error.push(m) });
  return { code, log, warn, error };
}

const LIMITS = ['A limitation sentence.'];
const alpha = { id: 'alpha', label: 'Alpha', kind: 'published-artifacts', artifactRoot: 'artifacts', limitations: LIMITS };
const beta = { id: 'beta', label: 'Beta', kind: 'in-memory-replay', artifactRoot: 'artifacts', replayOverlay: 'overlay.json', limitations: LIMITS };

let work: string;
let config: string;
let out: string;

beforeEach(() => {
  work = mkdtempSync(path.join(tmpdir(), 'reforge-lab-cli-'));
  makeTree(path.join(work, 'artifacts'));
  writeOverlay(path.join(work, 'overlay.json'));
  config = path.join(work, 'datasets.config.json');
  out = path.join(tmpdir(), `${path.basename(work)}-out`);
  write(config, { datasets: [alpha, beta] });
});

afterEach(() => {
  rmSync(work, { recursive: true, force: true });
  rmSync(out, { recursive: true, force: true });
});

function readIndex(): DatasetIndex {
  return JSON.parse(readFileSync(path.join(out, 'index.json'), 'utf8')) as DatasetIndex;
}

/** Every file below dir with its size and mtime. */
function snapshot(dir: string): Record<string, string> {
  const result: Record<string, string> = {};
  const walk = (current: string) => {
    for (const entry of readdirSync(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) walk(full);
      else {
        const s = statSync(full);
        result[path.relative(dir, full)] = `${s.size}:${s.mtimeMs}`;
      }
    }
  };
  walk(dir);
  return result;
}

describe('runExport: success', () => {
  it('exits 0, writes one bundle per dataset and an index that lists both', () => {
    const r = run(['--config', config, '--out-dir', out]);
    expect(r.code).toBe(0);
    expect(r.error).toEqual([]);
    expect(r.warn).toEqual([]);
    expect(readdirSync(out).sort()).toEqual(['alpha.json', 'beta.json', 'index.json']);
    expect(readIndex().datasets.map((d) => [d.id, d.file, d.functions])).toEqual([
      ['alpha', 'alpha.json', 8],
      ['beta', 'beta.json', 8],
    ]);
    expect(r.log.join('\n')).toContain('index: alpha, beta');
  });

  it('leaves no temporary file behind', () => {
    run(['--config', config, '--out-dir', out]);
    expect(readdirSync(out).filter((f) => f.endsWith('.tmp'))).toEqual([]);
  });

  it('is read-only on its inputs: file list, sizes and mtimes are unchanged', () => {
    const before = snapshot(work);
    expect(Object.keys(before).length).toBeGreaterThan(20);
    expect(run(['--config', config, '--out-dir', out]).code).toBe(0);
    expect(snapshot(work)).toEqual(before);
  });

  it('exports one dataset with --only and a root given on the command line', () => {
    const r = run(['--config', config, '--out-dir', out, '--only', 'alpha', '--artifact-root', path.join(work, 'artifacts')]);
    expect(r.code).toBe(0);
    expect(readIndex().datasets.map((d) => d.id)).toEqual(['alpha']);
  });
});

describe('runExport: a missing replay overlay', () => {
  it('exits 2, exports the other dataset and lists only what was written', () => {
    expect(run(['--config', config, '--out-dir', out]).code).toBe(0); // leaves an older beta.json behind
    rmSync(path.join(work, 'overlay.json'));
    const r = run(['--config', config, '--out-dir', out]);
    expect(r.code).toBe(2);
    expect(r.warn.join('\n')).toMatch(/SKIPPED beta: replay overlay .*overlay\.json not found/);
    expect(r.warn.join('\n')).toContain('incomplete: beta not exported');
    expect(readIndex().datasets.map((d) => d.id)).toEqual(['alpha']);
  });

  it('exits 2 on a first export, too: only the other bundle exists', () => {
    rmSync(path.join(work, 'overlay.json'));
    expect(run(['--config', config, '--out-dir', out]).code).toBe(2);
    expect(readdirSync(out).sort()).toEqual(['alpha.json', 'index.json']);
  });

  it('is an error (exit 1) when the dataset was asked for by name', () => {
    rmSync(path.join(work, 'overlay.json'));
    const r = run(['--config', config, '--out-dir', out, '--only', 'beta']);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toMatch(/export failed: beta: replay overlay .* not found/);
  });
});

describe('runExport: refused input exits 1 and writes nothing', () => {
  function expectFailure(argv: string[], message: RegExp): void {
    const r = run(argv);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toMatch(message);
    expect(existsSync(out)).toBe(false);
  }

  it('an unknown --only', () => {
    expectFailure(['--config', config, '--out-dir', out, '--only', 'gamma'], /--only gamma: no such dataset/);
  });

  it('--artifact-root without --only', () => {
    expectFailure(['--config', config, '--out-dir', out, '--artifact-root', path.join(work, 'artifacts')], /--artifact-root needs --only/);
  });

  it('an unknown or incomplete option', () => {
    expectFailure(['--config', config, '--out-dir', out, '--bogus', 'x'], /Unknown or incomplete argument "--bogus"/);
    expectFailure(['--config', config, '--out-dir'], /Unknown or incomplete argument "--out-dir"/);
  });

  it('a config with a duplicate id', () => {
    write(config, { datasets: [alpha, { ...beta, id: 'alpha' }] });
    expectFailure(['--config', config, '--out-dir', out], /datasets\[1\]\.id: "alpha" is used by two datasets/);
  });

  it('a config with an invalid kind', () => {
    write(config, { datasets: [{ ...alpha, kind: 'regenerated' }] });
    expectFailure(['--config', config, '--out-dir', out], /datasets\[0\]\.kind: expected one of published-artifacts, in-memory-replay/);
  });

  it('a config with empty limitations', () => {
    write(config, { datasets: [{ ...alpha, limitations: [] }] });
    expectFailure(['--config', config, '--out-dir', out], /datasets\[0\]\.limitations: expected a non-empty array/);
  });

  it('a config that is not there', () => {
    expectFailure(['--config', path.join(work, 'nope.json'), '--out-dir', out], /Cannot read dataset config/);
  });
});

describe('runExport: never writes into its inputs', () => {
  const root = () => path.join(work, 'artifacts');

  it('refuses an --out-dir inside the artifact root, naming both paths, before writing anything', () => {
    const inside = path.join(root(), 'public', 'data');
    const before = snapshot(work);
    const r = run(['--config', config, '--out-dir', inside]);
    expect(r.code).toBe(1);
    const message = r.error.join('\n');
    expect(message).toContain(inside);
    expect(message).toContain(root());
    expect(existsSync(inside)).toBe(false);
    expect(snapshot(work)).toEqual(before);
    expect(readdirSync(root()).sort()).toEqual(['results', 'synthetic']);
  });

  it('refuses an --out-dir equal to the artifact root', () => {
    const r = run(['--config', config, '--out-dir', root()]);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toContain(root());
    expect(existsSync(path.join(root(), 'index.json'))).toBe(false);
  });

  it('refuses a root given with --artifact-root as well', () => {
    const elsewhere = path.join(work, 'other-root');
    makeTree(elsewhere);
    const inside = path.join(elsewhere, 'out');
    const r = run(['--config', config, '--only', 'alpha', '--artifact-root', elsewhere, '--out-dir', inside]);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toContain(elsewhere);
    expect(existsSync(inside)).toBe(false);
  });

  it('refuses a directory inside the root whose name starts with two dots', () => {
    // "..out" is a child of the root, not a step out of it.
    const dotted = path.join(root(), '..out');
    const r = run(['--config', config, '--out-dir', dotted]);
    expect(r.code).toBe(1);
    expect(existsSync(dotted)).toBe(false);
  });

  it('refuses an --out-dir that reaches the root through a junction', () => {
    const link = path.join(work, 'link-to-artifacts');
    symlinkSync(root(), link, 'junction');
    const through = path.join(link, 'out');
    const r = run(['--config', config, '--out-dir', through]);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toMatch(/inside the artifact root/);
    expect(existsSync(path.join(root(), 'out'))).toBe(false);
  });

  it('refuses an --out-dir anywhere in the repository that holds the artifact root', () => {
    // The artifact tree lives inside the pipeline repository; nothing may be written there either.
    mkdirSync(path.join(work, '.git'));
    const inRepo = path.join(work, 'docs', 'export');
    const before = snapshot(work);
    const r = run(['--config', config, '--out-dir', inRepo]);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toMatch(/inside the repository/);
    expect(r.error.join('\n')).toContain(work);
    expect(snapshot(work)).toEqual(before);
  });

  it.each(['index', 'nul', 'CON', 'com1', 'LPT9'])('refuses the dataset id "%s", which is not usable as a file name here', (id) => {
    write(config, { datasets: [{ ...alpha, id }] });
    const r = run(['--config', config, '--out-dir', out]);
    expect(r.code).toBe(1);
    expect(r.error.join('\n')).toMatch(/reserved/);
    expect(existsSync(out)).toBe(false);
  });

  it('accepts a sibling whose name merely starts with the root\'s name', () => {
    const sibling = path.join(work, 'artifacts-out');
    mkdirSync(work, { recursive: true });
    expect(run(['--config', config, '--out-dir', sibling]).code).toBe(0);
    expect(existsSync(path.join(sibling, 'index.json'))).toBe(true);
  });

  it('only looks at the datasets being exported', () => {
    const otherRoot = path.join(work, 'other-root');
    makeTree(otherRoot);
    write(config, { datasets: [alpha, { ...alpha, id: 'other', artifactRoot: 'other-root' }] });
    const inOther = path.join(otherRoot, 'out');
    expect(run(['--config', config, '--only', 'alpha', '--out-dir', inOther]).code).toBe(0);
    expect(run(['--config', config, '--out-dir', path.join(otherRoot, 'out2')]).code).toBe(1);
  });
});
