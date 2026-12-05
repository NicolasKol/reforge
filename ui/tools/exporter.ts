/**
 * Exporter: artifact tree (+ optional replay overlay) → one dataset bundle.
 *
 * Read-only on its inputs. Anything that does not have the shape this file
 * expects stops the export with the offending path in the message; things
 * that are merely worth knowing are measured and written to
 * `provenance.notes` / `provenance.counts` instead of being smoothed over.
 */

import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import {
  BUNDLE_SCHEMA_VERSION,
  LEVELS,
  STORED_ROW_FIELDS,
  functionKey,
  stableKey,
} from '../src/core/bundle.ts';
import { GATE_IDS } from '../src/core/gates.ts';
import type {
  AlignmentEntry,
  Bundle,
  DatasetInfo,
  Decompiled,
  JoinedRow,
  PipelineRepoInfo,
  Prediction,
  Program,
  ReplayInfo,
  SourceFile,
  SourceOrigin,
  StoredJoinedRow,
  TsFunction,
} from '../src/core/bundle.ts';

/** Bump when the bundle's content changes; a test holds exported bundles to it. */
export const EXPORTER_VERSION = '0.2.0';
export const OVERLAY_FORMAT = 'reforge-lab-replay-overlay';

/**
 * JOINER_VERSION → does a tier require a ground-truth name?
 * (diagnostics.py::_assign_confidence_tier gained `has_name` in v1.3.)
 * An unknown version stops the export: the gate module would not know which
 * rule produced the stored tiers.
 */
export const TIER_REQUIRES_NAME_BY_JOINER: Readonly<Record<string, boolean>> = {
  'v1.2': false,
  'v1.3': true,
};

/** join_dwarf_ts JoinProfile.v0().excluded_path_prefixes */
export const DEFAULT_EXCLUDED_PREFIXES: readonly string[] = [
  '/usr/include',
  '/usr/lib/gcc',
  '<built-in>',
  '<command-line>',
];

type Json = Record<string, unknown>;

// ── Reading ─────────────────────────────────────────────────────────────────

export function readJson(file: string): Json {
  let text: string;
  try {
    text = readFileSync(file, 'utf8');
  } catch (err) {
    throw new Error(`Cannot read ${file}: ${(err as Error).message}`);
  }
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch (err) {
    throw new Error(`Invalid JSON in ${file}: ${(err as Error).message}`);
  }
  if (value === null || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error(`${file}: expected a JSON object at the top level`);
  }
  return value as Json;
}

export function readJsonl(file: string): Json[] {
  let text: string;
  try {
    text = readFileSync(file, 'utf8');
  } catch (err) {
    throw new Error(`Cannot read ${file}: ${(err as Error).message}`);
  }
  const rows: Json[] = [];
  const lines = text.split('\n');
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i]!.trim();
    if (line === '') continue;
    try {
      rows.push(JSON.parse(line) as Json);
    } catch (err) {
      throw new Error(`Invalid JSON in ${file} line ${i + 1}: ${(err as Error).message}`);
    }
  }
  return rows;
}

function listDirs(dir: string): string[] {
  return readdirSync(dir, { withFileTypes: true })
    .filter((e) => e.isDirectory())
    .map((e) => e.name)
    .sort();
}

function walkFiles(dir: string, rel = ''): string[] {
  const out: string[] = [];
  for (const e of readdirSync(path.join(dir, rel), { withFileTypes: true })) {
    const childRel = rel === '' ? e.name : `${rel}/${e.name}`;
    if (e.isDirectory()) out.push(...walkFiles(dir, childRel));
    else if (e.isFile()) out.push(childRel);
  }
  return out.sort();
}

function sha256(data: Buffer | string): string {
  return createHash('sha256').update(data).digest('hex');
}

function str(value: unknown, what: string): string {
  if (typeof value !== 'string') throw new Error(`${what}: expected a string, got ${JSON.stringify(value)}`);
  return value;
}

function num(value: unknown, what: string): number {
  if (typeof value !== 'number' || Number.isNaN(value)) {
    throw new Error(`${what}: expected a number, got ${JSON.stringify(value)}`);
  }
  return value;
}

function strOrNull(value: unknown, what: string): string | null {
  return value === null || value === undefined ? null : str(value, what);
}

function numOrNull(value: unknown, what: string): number | null {
  return value === null || value === undefined ? null : num(value, what);
}

function strArray(value: unknown, what: string): string[] {
  if (!Array.isArray(value) || !value.every((v) => typeof v === 'string')) {
    throw new Error(`${what}: expected a string array, got ${JSON.stringify(value)}`);
  }
  return value as string[];
}

// ── Origin map (port of join_dwarf_ts/core/origin_map.py) ───────────────────

const LINE_DIRECTIVE = /^#(?:\s*line)?\s+(\d+)\s+"((?:[^"\\]|\\.)*)"(?:\s+([\d\s]*))?$/;

export type OriginLine = readonly [file: string, line: number] | null;

/**
 * Forward map: 0-based .i line → (original path, original line), or null for
 * line markers, system headers and synthetic paths. Same rules as the
 * pipeline's build_origin_map, so a span maps back exactly where stage 3
 * looked for it.
 */
export function buildOriginMap(iText: string, excludedPrefixes: readonly string[]): OriginLine[] {
  const lines = iText.split('\n');
  const forward: OriginLine[] = new Array<OriginLine>(lines.length).fill(null);
  let currentPath: string | null = null;
  let currentLine = 0;
  let excluded = true;

  for (let i = 0; i < lines.length; i++) {
    const m = LINE_DIRECTIVE.exec(lines[i]!.trimEnd());
    if (m) {
      currentLine = Number(m[1]);
      currentPath = m[2]!.replaceAll('\\\\', '\\').replaceAll('\\"', '"');
      excluded =
        (currentPath.startsWith('<') && currentPath.endsWith('>')) ||
        excludedPrefixes.some((p) => currentPath!.startsWith(p));
      // GCC flag 3 marks a system header.
      if (m[3] && m[3].split(/\s+/).includes('3')) excluded = true;
      continue;
    }
    if (currentPath !== null) {
      if (!excluded) forward[i] = [currentPath, currentLine];
      currentLine += 1;
    }
  }
  return forward;
}

/**
 * Origin of a .i line span: the first and last lines of the span that map
 * back to source. null when nothing maps, or when the two ends map to
 * different files.
 */
export function spanOrigin(forward: readonly OriginLine[], startLine: number, endLine: number): SourceOrigin | null {
  let first: OriginLine = null;
  let last: OriginLine = null;
  for (let i = startLine; i <= endLine && i < forward.length; i++) {
    const o = forward[i] ?? null;
    if (o === null) continue;
    if (first === null) first = o;
    last = o;
  }
  if (first === null || last === null || first[0] !== last[0]) return null;
  return { file: first[0], start_line: first[1], end_line: last[1] };
}

// ── Joined rows ─────────────────────────────────────────────────────────────

const KNOWN_TIERS = new Set(['GOLD', 'SILVER', 'BRONZE', '']);
const ROW_FIELD_SET = new Set<string>(STORED_ROW_FIELDS);

/**
 * Value domains of the strings the gates compare against (data/enums.py and
 * policy/verdict.py). A value outside them would not fail the export's type
 * checks but would silently fail a gate, so it stops the export instead.
 */
const DOMAINS: Readonly<Record<string, ReadonlySet<string | null>>> = {
  dwarf_oracle_verdict: new Set(['ACCEPT', 'WARN', 'REJECT']),
  align_verdict: new Set(['MATCH', 'AMBIGUOUS', 'NO_MATCH', 'NON_TARGET', null]),
  ghidra_match_kind: new Set(['JOINED_STRONG', 'JOINED_WEAK', 'MULTI_MATCH', 'NO_MATCH', 'NO_RANGE']),
  cfg_completeness: new Set(['HIGH', 'MEDIUM', 'LOW', null]),
  hc_reject_reason: new Set([...GATE_IDS, null]),
};

/** Check a raw row against the 61-field schema; throw on any deviation. */
export function validateStoredRow(raw: unknown, where: string): StoredJoinedRow {
  if (raw === null || typeof raw !== 'object' || Array.isArray(raw)) {
    throw new Error(`${where}: row is not an object`);
  }
  const row = raw as Json;
  const keys = Object.keys(row);
  const missing = STORED_ROW_FIELDS.filter((f) => !(f in row));
  const extra = keys.filter((k) => !ROW_FIELD_SET.has(k));
  if (missing.length > 0 || extra.length > 0) {
    throw new Error(
      `${where}: row does not have the expected ${STORED_ROW_FIELDS.length} fields ` +
        `(missing: ${missing.join(', ') || 'none'}; unexpected: ${extra.join(', ') || 'none'})`,
    );
  }
  // The fields the gate module computes on must have the types it assumes.
  str(row.test_case, `${where}.test_case`);
  str(row.opt, `${where}.opt`);
  str(row.dwarf_function_id, `${where}.dwarf_function_id`);
  str(row.dwarf_oracle_verdict, `${where}.dwarf_oracle_verdict`);
  str(row.ghidra_match_kind, `${where}.ghidra_match_kind`);
  strOrNull(row.dwarf_function_name, `${where}.dwarf_function_name`);
  strOrNull(row.align_verdict, `${where}.align_verdict`);
  strOrNull(row.cfg_completeness, `${where}.cfg_completeness`);
  strOrNull(row.hc_reject_reason, `${where}.hc_reject_reason`);
  numOrNull(row.align_n_candidates, `${where}.align_n_candidates`);
  numOrNull(row.align_overlap_ratio, `${where}.align_overlap_ratio`);
  numOrNull(row.decl_line, `${where}.decl_line`);
  numOrNull(row.decl_column, `${where}.decl_column`);
  num(row.pc_overlap_ratio, `${where}.pc_overlap_ratio`);
  num(row.pc_overlap_bytes, `${where}.pc_overlap_bytes`);
  num(row.n_near_ties, `${where}.n_near_ties`);
  num(row.dwarf_total_range_bytes, `${where}.dwarf_total_range_bytes`);
  strArray(row.warning_tags, `${where}.warning_tags`);
  for (const flag of [
    'is_high_confidence', 'is_aux_function', 'is_import_proxy', 'is_external_block',
    'is_thunk', 'eligible_for_gold', 'eligible_for_join',
  ] as const) {
    if (typeof row[flag] !== 'boolean') {
      throw new Error(`${where}.${flag}: expected a boolean, got ${JSON.stringify(row[flag])}`);
    }
  }
  if (typeof row.confidence_tier !== 'string' || !KNOWN_TIERS.has(row.confidence_tier)) {
    throw new Error(`${where}.confidence_tier: unknown tier ${JSON.stringify(row.confidence_tier)}`);
  }
  for (const [field, domain] of Object.entries(DOMAINS)) {
    const value = (row[field] ?? null) as string | null;
    if (!domain.has(value)) {
      throw new Error(`${where}.${field}: unknown value ${JSON.stringify(row[field])} (known: ${[...domain].join(', ')})`);
    }
  }
  return row as unknown as StoredJoinedRow;
}

// ── Replay overlay ──────────────────────────────────────────────────────────

export interface ReplayOverlay {
  file: string;
  sha256: string;
  convertedAt: string;
  picklePath: string;
  pickleSha256: string;
  replayMeta: Record<string, unknown>;
  joinedByBinary: Map<string, Json[]>;
  alignmentByBinary: Map<string, Json>;
  joinerVersions: string[];
  oracleVersions: string[];
  binariesWithViolations: string[];
}

export function readReplayOverlay(file: string): ReplayOverlay {
  let text: string;
  try {
    text = readFileSync(file, 'utf8');
  } catch (err) {
    throw new Error(`Cannot read replay overlay ${file}: ${(err as Error).message}`);
  }
  let doc: Json;
  try {
    doc = JSON.parse(text) as Json;
  } catch (err) {
    throw new Error(`Invalid JSON in replay overlay ${file}: ${(err as Error).message}`);
  }
  if (doc.format !== OVERLAY_FORMAT || doc.version !== 1) {
    throw new Error(`${file} is not a ${OVERLAY_FORMAT} v1 file (format=${String(doc.format)}, version=${String(doc.version)})`);
  }
  const isObject = (v: unknown): v is Json => v !== null && typeof v === 'object' && !Array.isArray(v);
  for (const field of ['source', 'alignment', 'join_reports', 'replay_meta'] as const) {
    if (!isObject(doc[field])) throw new Error(`${file}: "${field}" is missing or not an object`);
  }
  if (!Array.isArray(doc.oracle_versions)) throw new Error(`${file}: "oracle_versions" is missing or not an array`);
  const source = doc.source as Json;
  const joined = doc.joined;
  if (!Array.isArray(joined)) throw new Error(`${file}: "joined" is not an array`);
  for (const [binary, report] of Object.entries(doc.join_reports as Record<string, Json>)) {
    str(report.joiner_version, `${file} join_reports[${binary}].joiner_version`);
  }

  const joinedByBinary = new Map<string, Json[]>();
  for (const r of joined as Json[]) {
    const binary = `${str(r.test_case, `${file} joined.test_case`)}|${str(r.opt, `${file} joined.opt`)}`;
    let list = joinedByBinary.get(binary);
    if (!list) joinedByBinary.set(binary, (list = []));
    list.push(r);
  }
  const alignmentByBinary = new Map<string, Json>(Object.entries(doc.alignment as Record<string, Json>));
  const joinerVersions = [
    ...new Set(Object.values(doc.join_reports as Record<string, Json>).map((r) => String(r.joiner_version))),
  ].sort();

  return {
    file,
    sha256: sha256(text),
    convertedAt: str(doc.converted_at, `${file} converted_at`),
    picklePath: str(source.pickle_path, `${file} source.pickle_path`),
    pickleSha256: str(source.pickle_sha256, `${file} source.pickle_sha256`),
    replayMeta: doc.replay_meta as Record<string, unknown>,
    joinedByBinary,
    alignmentByBinary,
    joinerVersions,
    oracleVersions: strArray(doc.oracle_versions, `${file} oracle_versions`),
    // Required: a missing list must not read as "no violations".
    binariesWithViolations: strArray(doc.binaries_with_invariant_violations, `${file} binaries_with_invariant_violations`),
  };
}

// ── Pipeline repo ───────────────────────────────────────────────────────────

/** Walk up from `start` to the directory that holds `.git`. */
export function findGitRoot(start: string): string | null {
  let dir = path.resolve(start);
  for (;;) {
    if (existsSync(path.join(dir, '.git'))) return dir;
    const parent = path.dirname(dir);
    if (parent === dir) return null;
    dir = parent;
  }
}

/** Commit, branch and dirtiness of the pipeline repo. Never writes to it. */
export function readPipelineRepo(repoPath: string): PipelineRepoInfo {
  const git = (...args: string[]): string =>
    // --no-optional-locks: do not refresh the index of a tree someone else is working in.
    // core.fsmonitor=false: `git status` would otherwise run a command named in the repository's own config.
    execFileSync('git', ['--no-optional-locks', '-c', 'core.fsmonitor=false', '-C', repoPath, ...args], { encoding: 'utf8' }).trim();
  const status = git('status', '--porcelain');
  return {
    path: repoPath,
    commit: git('rev-parse', 'HEAD'),
    branch: git('rev-parse', '--abbrev-ref', 'HEAD'),
    dirty_paths: status === '' ? 0 : status.split('\n').length,
  };
}

// ── Bundle ──────────────────────────────────────────────────────────────────

export interface BuildOptions {
  artifactRoot: string;
  dataset: DatasetInfo;
  /** Replaces joined rows and alignment of the artifact tree. */
  overlay?: ReplayOverlay | null;
  /** null: provenance records that the repo could not be read, and why. */
  pipelineRepo: PipelineRepoInfo | null;
  pipelineRepoNote?: string;
  now?: Date;
  /**
   * When given, provenance records the artifact root, the pipeline repo and the overlay file
   * relative to this directory (forward slashes) and the source pickle by file name only, so
   * that a bundle carries no absolute path of the machine it was built on. The CLI passes the
   * lab folder; rescore.py resolves the recorded paths against the same folder.
   */
  recordPathsRelativeTo?: string;
}

/** `target` as recorded in provenance: relative to `base` when one is given, else as it is. */
export function recordedPath(target: string, base: string | undefined): string {
  if (base === undefined) return target;
  const rel = path.relative(path.resolve(base), path.resolve(target));
  // Another drive has no relative path: keep the name, never the absolute location.
  if (path.isAbsolute(rel)) return path.basename(target);
  return rel === '' ? '.' : rel.split(path.sep).join('/');
}

function increment(map: Record<string, number>, key: string, by = 1): void {
  map[key] = (map[key] ?? 0) + by;
}

function addVersion(versions: Record<string, Set<string>>, key: string, value: unknown): void {
  if (value === null || value === undefined || value === '') return;
  (versions[key] ??= new Set()).add(String(value));
}

function readProgram(root: string, testCase: string, notes: string[]): { program: Program; tsOrigins: number } {
  const dir = path.join(root, 'synthetic', testCase);

  const srcDir = path.join(dir, 'src');
  const source_files: SourceFile[] = walkFiles(srcDir).map((rel) => ({
    path: rel,
    text: readFileSync(path.join(srcDir, rel), 'utf8'),
  }));

  const tsDoc = readJson(path.join(dir, 'oracle_ts', 'oracle_ts_functions.json'));
  if (!Array.isArray(tsDoc.functions)) throw new Error(`${testCase}: oracle_ts_functions.json has no "functions" array`);

  // .i files are addressed by container path in ts_func_id; on disk they sit
  // in preprocess/ under the same basename (the pipeline matches the same way).
  const iCache = new Map<string, { tuPath: string; bytes: Buffer; forward: OriginLine[] }>();
  const loadI = (tuPath: string) => {
    const base = tuPath.slice(tuPath.lastIndexOf('/') + 1);
    // The name comes from inside the artifact tree; it must stay a file name. On
    // Windows "..\..\x" has no "/" and would otherwise be joined as a path.
    if (base === '' || base === '.' || base === '..' || /[\\/:]/.test(base)) {
      throw new Error(`${testCase}: translation unit "${tuPath}" is not a plain file name under preprocess/`);
    }
    let entry = iCache.get(base);
    if (!entry) {
      const file = path.join(dir, 'preprocess', base);
      const bytes = readFileSync(file);
      entry = { tuPath, bytes, forward: buildOriginMap(bytes.toString('utf8'), DEFAULT_EXCLUDED_PREFIXES) };
      iCache.set(base, entry);
    } else if (entry.tuPath !== tuPath) {
      // Two translation units with one basename would be cut from the same file.
      throw new Error(`${testCase}: translation units ${entry.tuPath} and ${tuPath} share the basename ${base}; cannot tell their .i files apart`);
    }
    return entry;
  };

  let tsOrigins = 0;
  const seen = new Set<string>();
  const ts_functions: TsFunction[] = (tsDoc.functions as Json[]).map((f, i) => {
    const where = `${testCase} oracle_ts_functions[${i}]`;
    const ts_func_id = str(f.ts_func_id, `${where}.ts_func_id`);
    if (seen.has(ts_func_id)) throw new Error(`${where}: duplicate ts_func_id ${ts_func_id}`);
    seen.add(ts_func_id);
    // ts_func_id = tu_path:start_byte:end_byte:context_hash
    const parts = ts_func_id.split(':');
    if (parts.length < 4) throw new Error(`${where}: unexpected ts_func_id format ${ts_func_id}`);
    const tu_path = parts.slice(0, -3).join(':');
    const start_byte = num(f.start_byte, `${where}.start_byte`);
    const end_byte = num(f.end_byte, `${where}.end_byte`);
    const start_line = num(f.start_line, `${where}.start_line`);
    const end_line = num(f.end_line, `${where}.end_line`);
    const { bytes, forward } = loadI(tu_path);
    if (end_byte > bytes.length || start_byte > end_byte) {
      throw new Error(`${where}: byte span ${start_byte}..${end_byte} is outside ${tu_path} (${bytes.length} bytes)`);
    }
    const origin = spanOrigin(forward, start_line, end_line);
    if (origin) tsOrigins += 1;
    return {
      ts_func_id,
      name: strOrNull(f.name, `${where}.name`),
      tu_path,
      verdict: str(f.verdict, `${where}.verdict`),
      reasons: strArray(f.reasons ?? [], `${where}.reasons`),
      context_hash: str(f.context_hash, `${where}.context_hash`),
      start_line,
      end_line,
      start_byte,
      end_byte,
      text: bytes.subarray(start_byte, end_byte).toString('utf8'),
      origin,
    };
  });

  if (source_files.length === 0) notes.push(`${testCase}: no files under src/.`);
  return { program: { test_case: testCase, source_files, ts_functions }, tsOrigins };
}

function alignmentEntries(doc: Json, where: string, counts: Record<string, number>): Map<string, AlignmentEntry> {
  const out = new Map<string, AlignmentEntry>();
  if (!Array.isArray(doc.pairs) || !Array.isArray(doc.non_targets)) {
    throw new Error(`${where}: alignment document lacks "pairs" or "non_targets"`);
  }
  for (const p of doc.pairs as Json[]) {
    const id = str(p.dwarf_function_id, `${where} pair.dwarf_function_id`);
    if (!Array.isArray(p.candidates)) throw new Error(`${where} ${id}: "candidates" is not an array`);
    out.set(id, {
      kind: 'pair',
      verdict: str(p.verdict, `${where} ${id}.verdict`),
      reasons: strArray(p.reasons ?? [], `${where} ${id}.reasons`),
      overlap_count: num(p.overlap_count, `${where} ${id}.overlap_count`),
      total_count: num(p.total_count, `${where} ${id}.total_count`),
      overlap_ratio: num(p.overlap_ratio, `${where} ${id}.overlap_ratio`),
      gap_count: num(p.gap_count, `${where} ${id}.gap_count`),
      best_ts_func_id: strOrNull(p.best_ts_func_id, `${where} ${id}.best_ts_func_id`),
      candidates: (p.candidates as Json[]).map((c, i) => ({
        ts_func_id: str(c.ts_func_id, `${where} ${id}.candidates[${i}].ts_func_id`),
        tu_path: str(c.tu_path, `${where} ${id}.candidates[${i}].tu_path`),
        function_name: strOrNull(c.function_name, `${where} ${id}.candidates[${i}].function_name`),
        context_hash: str(c.context_hash, `${where} ${id}.candidates[${i}].context_hash`),
        overlap_count: num(c.overlap_count, `${where} ${id}.candidates[${i}].overlap_count`),
        overlap_ratio: num(c.overlap_ratio, `${where} ${id}.candidates[${i}].overlap_ratio`),
        gap_count: num(c.gap_count, `${where} ${id}.candidates[${i}].gap_count`),
      })),
    });
  }
  for (const nt of doc.non_targets as Json[]) {
    const id = str(nt.dwarf_function_id, `${where} non_target.dwarf_function_id`);
    // function_table.py: a pair wins over a non-target entry with the same id.
    if (out.has(id)) {
      counts.alignment_ids_listed_as_pair_and_non_target! += 1;
      continue;
    }
    out.set(id, {
      kind: 'non_target',
      dwarf_verdict: str(nt.dwarf_verdict, `${where} ${id}.dwarf_verdict`),
      dwarf_reasons: strArray(nt.dwarf_reasons ?? [], `${where} ${id}.dwarf_reasons`),
    });
  }
  return out;
}

function readPredictions(
  root: string,
  rowsByKey: Map<string, JoinedRow>,
  counts: Record<string, number>,
  notes: string[],
): Bundle['predictions'] {
  const llmDir = path.join(root, 'results', 'llm');
  const by_key: Record<string, Record<string, Prediction>> = {};
  const models = new Set<string>();
  counts.experiments = 0;
  counts.predictions = 0;
  counts.predictions_with_three_names = 0;
  counts.predictions_with_an_empty_name = 0;
  counts.predictions_parse_failed = 0;
  counts.predictions_without_function_row = 0;
  counts.predictions_for_other_ghidra_function = 0;

  if (!existsSync(llmDir)) {
    notes.push(`No stored model outputs: ${llmDir} does not exist.`);
    return { models: [], by_key };
  }
  for (const experiment of listDirs(llmDir)) {
    const file = path.join(llmDir, experiment, 'results.jsonl');
    if (!existsSync(file)) {
      notes.push(`Experiment ${experiment} has no results.jsonl; skipped.`);
      continue;
    }
    counts.experiments += 1;
    readJsonl(file).forEach((r, i) => {
      const where = `${file} line ${i + 1}`;
      const key = functionKey(
        str(r.test_case, `${where}.test_case`),
        str(r.opt, `${where}.opt`),
        str(r.dwarf_function_id, `${where}.dwarf_function_id`),
      );
      const model = str(r.model, `${where}.model`);
      const meta = (r.metadata ?? {}) as Json;
      if (!Array.isArray(meta.predictions)) throw new Error(`${where}: metadata.predictions is not an array`);
      // Names stay in the model's order, empty answers included: dropping one would shift the ranks after it.
      const names = (meta.predictions as Json[]).map((p, j) => str(p.name, `${where}.metadata.predictions[${j}].name`));
      if (typeof meta.parse_ok !== 'boolean') {
        throw new Error(`${where}.metadata.parse_ok: expected a boolean, got ${JSON.stringify(meta.parse_ok)}`);
      }
      const prediction: Prediction = {
        experiment_id: str(r.experiment_id, `${where}.experiment_id`),
        names,
        parse_ok: meta.parse_ok,
        parse_error: strOrNull(meta.parse_error, `${where}.metadata.parse_error`),
        ghidra_func_id: strOrNull(r.ghidra_func_id, `${where}.ghidra_func_id`),
      };
      counts.predictions! += 1;
      if (names.length === 3 && names.every((n) => n !== '')) counts.predictions_with_three_names! += 1;
      if (names.some((n) => n === '')) counts.predictions_with_an_empty_name! += 1;
      if (!prediction.parse_ok) counts.predictions_parse_failed! += 1;

      const row = rowsByKey.get(key);
      if (!row) {
        counts.predictions_without_function_row! += 1;
        return;
      }
      if (row.ghidra_func_id !== prediction.ghidra_func_id) counts.predictions_for_other_ghidra_function! += 1;
      const slot = (by_key[key] ??= {});
      if (slot[model]) throw new Error(`${where}: second prediction of ${model} for ${key}`);
      slot[model] = prediction;
      models.add(model);
    });
  }
  if (counts.predictions_without_function_row > 0) {
    notes.push(`${counts.predictions_without_function_row} stored predictions refer to no function row of this dataset and were left out.`);
  }
  if (counts.predictions_for_other_ghidra_function > 0) {
    notes.push(`${counts.predictions_for_other_ghidra_function} predictions were made on a different Ghidra function than the one this dataset joins the row to.`);
  }
  const short = counts.predictions - counts.predictions_with_three_names;
  if (short > 0) {
    notes.push(
      `${short} of ${counts.predictions} predictions do not carry three non-empty names ` +
        `(${counts.predictions_parse_failed} failed to parse, ${counts.predictions_with_an_empty_name} contain an empty name).`,
    );
  }
  return { models: [...models].sort(), by_key };
}

export function buildBundle(options: BuildOptions): Bundle {
  const root = path.resolve(options.artifactRoot);
  const overlay = options.overlay ?? null;
  const synthetic = path.join(root, 'synthetic');
  if (!existsSync(synthetic) || !statSync(synthetic).isDirectory()) {
    throw new Error(`${root} is not an artifact root: it has no synthetic/ directory`);
  }
  const testCases = listDirs(synthetic);
  if (testCases.length === 0) throw new Error(`${synthetic} contains no program directories`);

  const notes: string[] = [];
  const counts: Record<string, number> = {};
  const counts_by_level: Record<string, Record<string, number>> = {};
  const versions: Record<string, Set<string>> = {};
  const timestamps: string[] = [];

  const programs: Program[] = [];
  const functions: JoinedRow[] = [];
  const alignment: Record<string, AlignmentEntry> = {};
  const decompiled: Record<string, Decompiled> = {};
  const rowsByKey = new Map<string, JoinedRow>();

  counts.ts_functions = 0;
  counts.ts_functions_with_source_origin = 0;
  counts.source_files = 0;
  counts.alignment_pairs = 0;
  counts.alignment_non_targets = 0;
  counts.alignment_candidates = 0;
  counts.rows_without_alignment_entry = 0;
  counts.rows_disagreeing_with_alignment_entry = 0;
  counts.alignment_ids_listed_as_pair_and_non_target = 0;

  const overlayBinariesUsed = new Set<string>();

  for (const tc of testCases) {
    const tcDir = path.join(synthetic, tc);
    const { program, tsOrigins } = readProgram(root, tc, notes);
    programs.push(program);
    counts.ts_functions += program.ts_functions.length;
    counts.ts_functions_with_source_origin += tsOrigins;
    counts.source_files += program.source_files.length;

    const receipt = readJson(path.join(tcDir, 'build_receipt.json'));
    addVersion(versions, 'gcc', (receipt.toolchain as Json | undefined)?.gcc_version);
    addVersion(versions, 'builder', (receipt.builder as Json | undefined)?.name);
    const tsReport = readJson(path.join(tcDir, 'oracle_ts', 'oracle_ts_report.json'));
    addVersion(versions, 'oracle_ts', tsReport.oracle_version);
    for (const tu of (tsReport.tu_reports ?? []) as Json[]) addVersion(versions, 'tree_sitter', tu.parser);

    for (const opt of LEVELS) {
      const binary = `${tc}|${opt}`;
      const levelDir = path.join(tcDir, opt);
      const where = `${tc}/${opt}`;

      // Stage 4 output is always the stored one.
      const ghidraDir = path.join(levelDir, 'stripped', 'ghidra_decompile');
      const ghidraReport = readJson(path.join(ghidraDir, 'report.json'));
      addVersion(versions, 'ghidra', ghidraReport.ghidra_version);
      addVersion(versions, 'analyzer_ghidra_decompile', ghidraReport.analyzer_version);
      if (typeof ghidraReport.timestamp === 'string') timestamps.push(ghidraReport.timestamp);
      const ghidraById = new Map<string, Json>();
      for (const g of readJsonl(path.join(ghidraDir, 'functions.jsonl'))) {
        ghidraById.set(str(g.function_id, `${where} ghidra function_id`), g);
      }

      let rawRows: Json[];
      let alignDoc: Json;
      if (overlay) {
        const o = overlay.joinedByBinary.get(binary);
        const a = overlay.alignmentByBinary.get(binary);
        if (!o || !a) throw new Error(`Replay overlay ${overlay.file} has no rows or no alignment for ${binary}`);
        rawRows = o;
        alignDoc = a;
        overlayBinariesUsed.add(binary);
      } else {
        const joinDir = path.join(levelDir, 'stripped', 'join_oracles_ghidra');
        rawRows = readJsonl(path.join(joinDir, 'joined_functions.jsonl'));
        alignDoc = readJson(path.join(levelDir, 'debug', 'join_dwarf_ts', 'alignment_pairs.json'));
        const joinReport = readJson(path.join(joinDir, 'join_report.json'));
        // Required for every binary: the tier rule is derived from it.
        const joiner = str(joinReport.joiner_version, `${where} join_report.joiner_version`);
        if (joiner === '') throw new Error(`${where} join_report.joiner_version is empty`);
        addVersion(versions, 'join_oracles_to_ghidra_decompile', joiner);
        if (typeof joinReport.timestamp === 'string') timestamps.push(joinReport.timestamp);
        const oracleReport = readJson(path.join(levelDir, 'debug', 'oracle', 'oracle_report.json'));
        addVersion(versions, 'oracle_dwarf', oracleReport.oracle_version);
        if (typeof oracleReport.timestamp === 'string') timestamps.push(oracleReport.timestamp);
      }
      addVersion(versions, 'join_dwarf_ts', alignDoc.joiner_version);

      const entries = alignmentEntries(alignDoc, `${where} alignment`, counts);
      const level = (counts_by_level[opt] ??= {});

      rawRows.forEach((raw, i) => {
        const stored = validateStoredRow(raw, `${where} joined row ${i + 1}`);
        if (stored.test_case !== tc || stored.opt !== opt) {
          throw new Error(`${where} joined row ${i + 1} claims to be ${stored.test_case}/${stored.opt}`);
        }
        const key = functionKey(tc, opt, stored.dwarf_function_id);
        if (rowsByKey.has(key)) throw new Error(`Duplicate function key ${key}`);
        const row: JoinedRow = { ...stored, key, stable_key: stableKey(stored) };
        rowsByKey.set(key, row);
        functions.push(row);

        increment(level, 'functions');
        if (row.eligible_for_gold) increment(level, 'eligible_for_gold');
        increment(level, row.confidence_tier === '' ? 'none' : row.confidence_tier);

        const entry = entries.get(row.dwarf_function_id);
        if (!entry) {
          counts.rows_without_alignment_entry! += 1;
        } else {
          alignment[key] = entry;
          if (entry.kind === 'pair') {
            counts.alignment_pairs! += 1;
            counts.alignment_candidates! += entry.candidates.length;
            const n = entry.candidates.length > 0 ? entry.candidates.length : null;
            if (
              entry.verdict !== row.align_verdict ||
              n !== row.align_n_candidates ||
              entry.overlap_ratio !== row.align_overlap_ratio
            ) {
              counts.rows_disagreeing_with_alignment_entry! += 1;
            }
          } else {
            counts.alignment_non_targets! += 1;
            if (row.align_verdict !== 'NON_TARGET') counts.rows_disagreeing_with_alignment_entry! += 1;
          }
        }

        if (row.ghidra_func_id !== null) {
          const g = ghidraById.get(row.ghidra_func_id);
          if (!g) throw new Error(`${key}: Ghidra function ${row.ghidra_func_id} is not in ${ghidraDir}/functions.jsonl`);
          decompiled[key] = {
            ghidra_func_id: row.ghidra_func_id,
            name: str(g.name, `${key} ghidra name`),
            entry_hex: str(g.entry_hex, `${key} ghidra entry_hex`),
            body_start_va: numOrNull(g.body_start_va, `${key} ghidra body_start_va`),
            body_end_va: numOrNull(g.body_end_va, `${key} ghidra body_end_va`),
            size_bytes: numOrNull(g.size_bytes, `${key} ghidra size_bytes`),
            c_line_count: numOrNull(g.c_line_count, `${key} ghidra c_line_count`),
            verdict: str(g.verdict, `${key} ghidra verdict`),
            warnings: strArray(g.warnings ?? [], `${key} ghidra warnings`),
            c_raw: strOrNull(g.c_raw, `${key} ghidra c_raw`),
          };
        }
      });
    }
  }

  let replay: ReplayInfo | null = null;
  if (overlay) {
    const unused = [...overlay.joinedByBinary.keys()].filter((b) => !overlayBinariesUsed.has(b));
    if (unused.length > 0) {
      throw new Error(`Replay overlay has rows for binaries that are not in the artifact tree: ${unused.join(', ')}`);
    }
    for (const v of overlay.joinerVersions) addVersion(versions, 'join_oracles_to_ghidra_decompile', v);
    for (const v of overlay.oracleVersions) addVersion(versions, 'oracle_dwarf', v);
    if (overlay.binariesWithViolations.length > 0) {
      notes.push(`The replay recorded invariant violations for: ${overlay.binariesWithViolations.join(', ')}.`);
    }
    notes.push(
      'Joined rows and alignment come from the replay overlay; Ghidra output, Tree-sitter output, ' +
        'preprocessed files and sources are read from the artifact tree unchanged.',
    );
    replay = {
      overlay_file: recordedPath(overlay.file, options.recordPathsRelativeTo),
      overlay_sha256: overlay.sha256,
      converted_at: overlay.convertedAt,
      // The pickle is identified by its hash; its location on the converting machine is not recorded.
      pickle_path: options.recordPathsRelativeTo === undefined ? overlay.picklePath : path.win32.basename(overlay.picklePath),
      pickle_sha256: overlay.pickleSha256,
      replay_meta: overlay.replayMeta,
    };
  }

  const joiners = [...(versions.join_oracles_to_ghidra_decompile ?? [])];
  if (joiners.length !== 1) {
    throw new Error(`Expected exactly one joiner version in the dataset, found: ${joiners.join(', ') || 'none'}`);
  }
  const joiner_version = joiners[0]!;
  const tier_requires_name = TIER_REQUIRES_NAME_BY_JOINER[joiner_version];
  if (tier_requires_name === undefined) {
    throw new Error(
      `Unknown joiner version ${joiner_version}: add its tier rule to TIER_REQUIRES_NAME_BY_JOINER ` +
        'after reading _assign_confidence_tier at that version.',
    );
  }

  counts.programs = programs.length;
  counts.functions = functions.length;
  counts.eligible_for_gold = functions.filter((r) => r.eligible_for_gold).length;
  counts.tier_gold = functions.filter((r) => r.confidence_tier === 'GOLD').length;
  counts.tier_silver = functions.filter((r) => r.confidence_tier === 'SILVER').length;
  counts.tier_bronze = functions.filter((r) => r.confidence_tier === 'BRONZE').length;
  counts.tier_none = functions.filter((r) => r.confidence_tier === '').length;
  counts.rows_without_name = functions.filter((r) => r.stable_key === null).length;
  counts.tiered_rows_without_name = functions.filter((r) => r.stable_key === null && r.confidence_tier !== '').length;
  counts.stable_keys = new Set(functions.map((r) => r.stable_key).filter((k) => k !== null)).size;
  counts.decompiled = Object.keys(decompiled).length;

  // Stable keys shared by several rows of one binary (per-TU copies of header functions).
  const perLevel = new Map<string, number>();
  for (const r of functions) {
    if (r.stable_key === null) continue;
    const k = `${r.opt}|${r.stable_key}`;
    perLevel.set(k, (perLevel.get(k) ?? 0) + 1);
  }
  counts.stable_keys_with_several_rows_at_one_level = [...perLevel.values()].filter((n) => n > 1).length;

  if (counts.rows_without_alignment_entry > 0) {
    notes.push(`${counts.rows_without_alignment_entry} function rows have no stage-3 alignment entry.`);
  }
  if (counts.rows_disagreeing_with_alignment_entry > 0) {
    notes.push(
      `${counts.rows_disagreeing_with_alignment_entry} function rows carry an alignment verdict, candidate count ` +
        'or overlap ratio that differs from their stage-3 alignment entry.',
    );
  }
  if (counts.alignment_ids_listed_as_pair_and_non_target > 0) {
    notes.push(
      `${counts.alignment_ids_listed_as_pair_and_non_target} DWARF functions are listed by stage 3 both as a pair and as a non-target; ` +
        'the pair is used, as the pipeline does.',
    );
  }
  if (counts.rows_without_name > 0) {
    notes.push(
      `${counts.rows_without_name} function rows have no ground-truth name (${counts.tiered_rows_without_name} of them tiered); ` +
        'they have no stable key and cannot be followed across levels.',
    );
  }
  if (counts.stable_keys_with_several_rows_at_one_level > 0) {
    notes.push(
      `The stable key is not unique within a level: ${counts.stable_keys_with_several_rows_at_one_level} ` +
        '(level, key) pairs have more than one DWARF entry (declarations repeated per compilation unit, ' +
        'and header functions compiled into several units).',
    );
  }
  const noOrigin = counts.ts_functions - counts.ts_functions_with_source_origin;
  if (noOrigin > 0) notes.push(`${noOrigin} of ${counts.ts_functions} Tree-sitter functions do not map back to a single source file.`);

  const predictions = readPredictions(root, rowsByKey, counts, notes);
  counts.prediction_models = predictions.models.length;
  counts.functions_with_predictions = Object.keys(predictions.by_key).length;

  if (options.pipelineRepo === null) {
    notes.push(`Pipeline repo commit not recorded: ${options.pipelineRepoNote ?? 'no repository given'}.`);
  } else if (options.pipelineRepo.dirty_paths > 0) {
    notes.push(
      `The pipeline repo had ${options.pipelineRepo.dirty_paths} modified or untracked paths at export time; ` +
        'the commit names the checkout, not necessarily the code that produced these rows.',
    );
  }

  timestamps.sort();
  return {
    schema_version: BUNDLE_SCHEMA_VERSION,
    dataset: options.dataset,
    policy: { joiner_version, tier_requires_name },
    provenance: {
      generated_at: (options.now ?? new Date()).toISOString(),
      exporter_version: EXPORTER_VERSION,
      artifact_root: recordedPath(root, options.recordPathsRelativeTo),
      pipeline_repo:
        options.pipelineRepo === null
          ? null
          : { ...options.pipelineRepo, path: recordedPath(options.pipelineRepo.path, options.recordPathsRelativeTo) },
      replay,
      versions: Object.fromEntries(
        Object.entries(versions)
          .sort(([a], [b]) => a.localeCompare(b))
          .map(([k, v]) => [k, [...v].sort()]),
      ),
      artifact_timestamps: {
        earliest: timestamps[0] ?? null,
        latest: timestamps[timestamps.length - 1] ?? null,
      },
      counts,
      counts_by_level,
      notes,
    },
    programs,
    functions,
    alignment,
    decompiled,
    predictions,
  };
}
