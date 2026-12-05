/**
 * The exporter CLI as a library: `runExport(argv, io)` returns the exit code and
 * never throws for a failed export (it reports on `io.error` and returns 1).
 * tools/export-bundle.ts is the thin wrapper that node runs.
 *
 *   --config <file>  --only <id>  --out-dir <dir>
 *   --artifact-root <dir>   (overrides the config; needs --only)
 *
 * Exit codes: 0 everything exported; 1 the export failed; 2 at least one
 * configured dataset was skipped because its replay overlay is missing.
 */

import { existsSync, mkdirSync, readFileSync, realpathSync, renameSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { BUNDLE_SCHEMA_VERSION } from '../src/core/bundle.ts';
import type { Bundle, DatasetIndex, DatasetKind, PipelineRepoInfo } from '../src/core/bundle.ts';
import { buildBundle, findGitRoot, readPipelineRepo, readReplayOverlay } from './exporter.ts';

interface DatasetConfig {
  id: string;
  label: string;
  kind: DatasetKind;
  artifactRoot: string;
  replayOverlay?: string;
  limitations: string[];
}

const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const KINDS: readonly string[] = ['published-artifacts', 'in-memory-replay'];

function parseArgs(argv: string[]): Record<string, string> {
  const known = new Set(['config', 'only', 'out-dir', 'artifact-root']);
  const out: Record<string, string> = {};
  for (let i = 0; i < argv.length; i += 2) {
    const flag = argv[i]!;
    const value = argv[i + 1];
    if (!flag.startsWith('--') || !known.has(flag.slice(2)) || value === undefined || value.startsWith('--')) {
      throw new Error(`Unknown or incomplete argument "${flag}". Options: ${[...known].map((k) => `--${k} <value>`).join(', ')}`);
    }
    out[flag.slice(2)] = value;
  }
  return out;
}

/** Read and check the dataset config; a malformed entry stops the export. */
function readConfig(file: string): DatasetConfig[] {
  let doc: unknown;
  try {
    doc = JSON.parse(readFileSync(file, 'utf8'));
  } catch (err) {
    throw new Error(`Cannot read dataset config ${file}: ${(err as Error).message}`);
  }
  const datasets = (doc as { datasets?: unknown } | null)?.datasets;
  if (!Array.isArray(datasets) || datasets.length === 0) throw new Error(`${file}: "datasets" must be a non-empty array`);
  const ids = new Set<string>();
  return datasets.map((raw: unknown, i) => {
    const d = raw as Partial<DatasetConfig> | null;
    const where = `${file} datasets[${i}]`;
    if (d === null || typeof d !== 'object') throw new Error(`${where}: not an object`);
    for (const field of ['id', 'label', 'artifactRoot'] as const) {
      if (typeof d[field] !== 'string' || d[field] === '') throw new Error(`${where}.${field}: expected a non-empty string`);
    }
    if (!/^[A-Za-z0-9_-]+$/.test(d.id!)) throw new Error(`${where}.id: "${d.id}" must consist of letters, digits, "-" and "_" (it becomes a file name)`);
    if (RESERVED_IDS.test(d.id!)) throw new Error(`${where}.id: "${d.id}" is reserved (it would collide with index.json or a device name)`);
    if (ids.has(d.id!)) throw new Error(`${where}.id: "${d.id}" is used by two datasets`);
    ids.add(d.id!);
    if (typeof d.kind !== 'string' || !KINDS.includes(d.kind)) throw new Error(`${where}.kind: expected one of ${KINDS.join(', ')}`);
    if (d.replayOverlay !== undefined && typeof d.replayOverlay !== 'string') throw new Error(`${where}.replayOverlay: expected a string`);
    if (!Array.isArray(d.limitations) || d.limitations.length === 0 || !d.limitations.every((t) => typeof t === 'string')) {
      throw new Error(`${where}.limitations: expected a non-empty array of sentences`);
    }
    return d as DatasetConfig;
  });
}

/**
 * The real location of a path that may not exist yet: the deepest existing
 * ancestor resolved through junctions, symlinks and short names, plus the
 * remaining segments. Comparing unresolved strings would let a junction that
 * points into a protected folder pass as "somewhere else".
 */
function realLocation(target: string): string {
  let existing = path.resolve(target);
  const rest: string[] = [];
  while (!existsSync(existing)) {
    const parent = path.dirname(existing);
    if (parent === existing) break;
    rest.unshift(path.basename(existing));
    existing = parent;
  }
  const real = existsSync(existing) ? realpathSync.native(existing) : existing;
  return path.join(real, ...rest);
}

/** True when `child` is `parent` or lies below it (path-aware: "a-out" is not inside "a", "a/..out" is). */
function isInside(child: string, parent: string): boolean {
  const rel = path.relative(realLocation(parent), realLocation(child));
  const stepsOut = rel === '..' || rel.startsWith(`..${path.sep}`);
  return rel === '' || (!stepsOut && !path.isAbsolute(rel));
}

/** File names Windows maps to devices, and the one the exporter writes itself. */
const RESERVED_IDS = /^(index|con|prn|aux|nul|com[0-9]|lpt[0-9])$/i;

/** Write through a temporary file so an interrupted export never leaves a truncated bundle. */
function writeAtomic(file: string, text: string): void {
  const tmp = `${file}.tmp`;
  writeFileSync(tmp, text);
  renameSync(tmp, file);
}

export interface CliIo {
  log: (message: string) => void;
  warn: (message: string) => void;
  error: (message: string) => void;
}

const CONSOLE_IO: CliIo = {
  log: (m) => console.log(m),
  warn: (m) => console.warn(m),
  error: (m) => console.error(m),
};

export function runExport(argv: string[], io: Partial<CliIo> = {}): number {
  const full: CliIo = { ...CONSOLE_IO, ...io };
  try {
    return exportDatasets(argv, full);
  } catch (err) {
    full.error(`export failed: ${(err as Error).message}`);
    return 1;
  }
}

function exportDatasets(argv: string[], io: CliIo): number {
  const args = parseArgs(argv);
  const configFile = path.resolve(args.config ?? path.join(APP_ROOT, 'datasets.config.json'));
  const configDir = path.dirname(configFile);
  const datasets = readConfig(configFile);
  const outDir = path.resolve(args['out-dir'] ?? path.join(APP_ROOT, 'public', 'data'));

  if (args.only && !datasets.some((d) => d.id === args.only)) {
    throw new Error(`--only ${args.only}: no such dataset in ${configFile}`);
  }
  if (args['artifact-root'] && !args.only) {
    throw new Error('--artifact-root needs --only <id>: it overrides the root of one dataset');
  }

  // A root given on the command line is relative to where the command is run;
  // one from the config is relative to the config file.
  const selected = datasets
    .filter((d) => !args.only || d.id === args.only)
    .map((ds) => ({
      ds,
      artifactRoot: args['artifact-root'] ? path.resolve(args['artifact-root']) : path.resolve(configDir, ds.artifactRoot),
    }));
  // Refuse before anything is written: the exporter must never put files into what it reads.
  for (const { artifactRoot } of selected) {
    if (isInside(outDir, artifactRoot)) {
      throw new Error(`--out-dir ${outDir} is inside the artifact root ${artifactRoot}; the exporter does not write into its inputs`);
    }
    // The artifact tree sits inside the pipeline repository, which is just as read-only for this tool.
    const repoRoot = findGitRoot(artifactRoot);
    if (repoRoot !== null && isInside(outDir, repoRoot)) {
      throw new Error(`--out-dir ${outDir} is inside the repository ${repoRoot} that holds the artifact root; the exporter does not write there`);
    }
  }
  mkdirSync(outDir, { recursive: true });

  const skipped: string[] = [];
  for (const { ds, artifactRoot } of selected) {

    let overlay = null;
    if (ds.replayOverlay) {
      const overlayFile = path.resolve(configDir, ds.replayOverlay);
      if (!existsSync(overlayFile)) {
        const message = `${ds.id}: replay overlay ${overlayFile} not found (create it with tools/pickle_to_replay.py)`;
        if (args.only) throw new Error(message);
        io.warn(`SKIPPED ${message}`);
        skipped.push(ds.id);
        continue;
      }
      overlay = readReplayOverlay(overlayFile);
    }

    let pipelineRepo: PipelineRepoInfo | null = null;
    let pipelineRepoNote: string | undefined;
    const repoRoot = findGitRoot(artifactRoot);
    if (repoRoot === null) {
      pipelineRepoNote = `no git repository above ${artifactRoot}`;
    } else {
      try {
        pipelineRepo = readPipelineRepo(repoRoot);
      } catch (err) {
        pipelineRepoNote = `git failed in ${repoRoot}: ${(err as Error).message}`;
      }
    }

    const bundle = buildBundle({
      artifactRoot,
      dataset: { id: ds.id, label: ds.label, kind: ds.kind, limitations: ds.limitations },
      overlay,
      pipelineRepo,
      pipelineRepoNote,
      // Bundles are shared; they must not carry absolute paths of this machine.
      recordPathsRelativeTo: APP_ROOT,
    });

    const file = path.join(outDir, `${ds.id}.json`);
    const json = JSON.stringify(bundle);
    writeAtomic(file, json);
    const c = bundle.provenance.counts;
    io.log(
      `${ds.id}: ${c.functions} function rows, ${c.programs} programs, ` +
        `tiers ${c.tier_gold}/${c.tier_silver}/${c.tier_bronze}, ${c.predictions} predictions ` +
        `→ ${file} (${(json.length / 1e6).toFixed(1)} MB)`,
    );
    for (const note of bundle.provenance.notes) io.log(`  note: ${note}`);
  }

  // The index lists every configured dataset that has a bundle on disk, with
  // that bundle's own generation time. A dataset skipped in this run is left
  // out even if an older bundle of it is still lying around.
  const index: DatasetIndex = { schema_version: BUNDLE_SCHEMA_VERSION, datasets: [] };
  for (const ds of datasets) {
    const file = path.join(outDir, `${ds.id}.json`);
    if (!existsSync(file) || skipped.includes(ds.id)) continue;
    const b = JSON.parse(readFileSync(file, 'utf8')) as Bundle;
    if (b.schema_version !== BUNDLE_SCHEMA_VERSION || b.dataset?.id !== ds.id) {
      io.warn(`NOT LISTED ${file}: schema version ${String(b.schema_version)} or dataset id does not match; export it again`);
      skipped.push(ds.id);
      continue;
    }
    index.datasets.push({
      id: b.dataset.id,
      label: b.dataset.label,
      kind: b.dataset.kind,
      file: `${ds.id}.json`,
      generated_at: b.provenance.generated_at,
      functions: b.functions.length,
    });
  }
  writeAtomic(path.join(outDir, 'index.json'), `${JSON.stringify(index, null, 2)}\n`);
  io.log(`index: ${index.datasets.map((d) => d.id).join(', ') || '(empty)'} → ${path.join(outDir, 'index.json')}`);

  if (skipped.length > 0) {
    io.warn(`incomplete: ${skipped.join(', ')} not exported`);
    return 2;
  }
  return 0;
}
