/**
 * Exporter tests: a small artifact tree built in a temp directory exercises
 * every input the exporter reads; the last block checks the real bundles.
 */
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { LEVELS, STORED_ROW_FIELDS, resolveSourceFile } from '../src/core/bundle.ts';
import { checkParity } from '../src/core/stats.ts';
import { EXPORTER_VERSION, buildBundle, buildOriginMap, readReplayOverlay, spanOrigin, validateStoredRow } from '../tools/exporter.ts';
import { DATASET, GHIDRA_ID, FN_TEXT, I_HEAD, MAIN_I, SRC, TS_ID, jsonl, makeTree, storedRow, write, writeOverlay } from './fixture.ts';
import type { TreeOptions } from './fixture.ts';
import { assertExported, configuredDatasetIds, loadBundle, loadIndex } from './helpers.ts';


let work: string;
let root: string;

beforeAll(() => {
  work = mkdtempSync(path.join(tmpdir(), 'reforge-lab-exporter-'));
  root = path.join(work, 'artifacts');
  makeTree(root);
});

afterAll(() => {
  rmSync(work, { recursive: true, force: true });
});

function build(artifactRoot = root) {
  return buildBundle({ artifactRoot, dataset: DATASET, pipelineRepo: null, pipelineRepoNote: 'fixture', now: new Date('2026-11-23T00:00:00Z') });
}

function variantTree(name: string, options: TreeOptions): string {
  const dir = path.join(work, name);
  makeTree(dir, options);
  return dir;
}

describe('buildOriginMap', () => {
  it('maps content lines, skips markers, system headers and synthetic paths', () => {
    const forward = buildOriginMap(MAIN_I, ['/usr/include']);
    expect(forward.slice(0, 8)).toEqual([null, null, null, null, null, [SRC, 3], [SRC, 4], [SRC, 5]]);
  });

  it('accepts the #line form and unescapes paths', () => {
    const forward = buildOriginMap('#line 10 "C:\\\\src\\\\a.c"\nx\ny', []);
    expect(forward).toEqual([null, ['C:\\src\\a.c', 10], ['C:\\src\\a.c', 11]]);
  });

  it('excludes system headers by flag even when the prefix is not listed', () => {
    expect(buildOriginMap('# 5 "/opt/sys/x.h" 1 3\nint y;', [])).toEqual([null, null]);
  });

  it('gives no origin to a span whose ends lie in different files', () => {
    const forward = buildOriginMap('# 1 "/a/src/a.c"\nx\n# 9 "/a/src/b.h"\ny', []);
    expect(spanOrigin(forward, 1, 3)).toBeNull();
    expect(spanOrigin(forward, 1, 1)).toEqual({ file: '/a/src/a.c', start_line: 1, end_line: 1 });
    expect(spanOrigin(forward, 0, 0)).toBeNull();
  });
});

describe('buildBundle on a fixture tree', () => {
  it('carries every row with its key and stable key', () => {
    const b = build();
    expect(b.schema_version).toBe(1);
    expect(b.functions).toHaveLength(8);
    const row = b.functions.find((r) => r.key === 'tprog|O2|cu0x0:die0x20')!;
    expect(row.stable_key).toBe(`tprog|${SRC}|3|5|add`);
    for (const field of STORED_ROW_FIELDS) expect(row).toHaveProperty(field);
    expect(new Set(b.functions.map((r) => r.key)).size).toBe(8);
  });

  it('lower-cases the name in the stable key and leaves dwarf_function_name alone', () => {
    const row = build().functions.find((r) => r.key === 'tprog|O3|cu0x0:die0x20')!;
    expect(row.dwarf_function_name).toBe('Add');
    expect(row.stable_key).toBe(`tprog|${SRC}|3|5|add`);
    expect(row.stable_key!.endsWith('|add')).toBe(true);
  });

  it('keeps stage-3 pairs with their candidates and marks non-targets', () => {
    const b = build();
    const pair = b.alignment['tprog|O0|cu0x0:die0x20']!;
    expect(pair.kind).toBe('pair');
    if (pair.kind === 'pair') expect(pair.candidates.map((c) => c.ts_func_id)).toEqual([TS_ID]);
    expect(b.alignment['tprog|O0|cu0x0:die0x10']).toEqual({ kind: 'non_target', dwarf_verdict: 'REJECT', dwarf_reasons: ['DECLARATION_ONLY'] });
    expect(b.provenance.counts.rows_disagreeing_with_alignment_entry).toBe(0);
  });

  it('attaches decompiled C to joined rows only', () => {
    const b = build();
    expect(b.decompiled['tprog|O0|cu0x0:die0x20']!.c_raw).toContain('FUN_00401000');
    expect(b.decompiled['tprog|O0|cu0x0:die0x10']).toBeUndefined();
    expect(Object.keys(b.decompiled)).toHaveLength(4);
  });

  it('reads sources recursively and maps the Tree-sitter span back to them', () => {
    const b = build();
    const program = b.programs[0]!;
    expect(program.source_files.map((f) => f.path)).toEqual(['inc/util.h', 'main.c']);
    const fn = program.ts_functions[0]!;
    expect(fn.text).toBe(FN_TEXT);
    expect(fn.origin).toEqual({ file: SRC, start_line: 3, end_line: 5 });
    expect(resolveSourceFile(program, fn.origin!.file)!.path).toBe('main.c');
    expect(resolveSourceFile(program, '/usr/include/stdio.h')).toBeNull();
  });

  it('carries predicted names without scores, and accounts for the ones it drops', () => {
    const b = build();
    expect(b.predictions.models).toEqual(['vendor/model-a', 'vendor/model-b']);
    const forRow = b.predictions.by_key['tprog|O0|cu0x0:die0x20']!;
    expect(forRow['vendor/model-a']).toEqual({ experiment_id: 'bench_x_gold_O0_L2_topk3', names: ['add_ints', 'sum_two', 'add'], parse_ok: true, parse_error: null, ghidra_func_id: GHIDRA_ID });
    // An empty answer keeps its place: dropping it would shift the ranks after it.
    expect(forRow['vendor/model-b']!.names).toEqual(['']);
    expect(forRow['vendor/model-b']!.parse_ok).toBe(false);
    expect(JSON.stringify(b.predictions)).not.toContain('confidence');
    expect(b.provenance.counts).toMatchObject({
      predictions: 3, predictions_with_three_names: 2, predictions_with_an_empty_name: 1,
      predictions_parse_failed: 1, predictions_without_function_row: 1,
    });
    expect(b.provenance.notes.join('\n')).toContain('1 stored predictions refer to no function row');
    expect(b.provenance.notes.join('\n')).toContain('1 of 3 predictions do not carry three non-empty names');
  });

  it('keeps an empty name at its rank', () => {
    const dir = variantTree('empty-middle', {});
    write(
      path.join(dir, 'results', 'llm', 'bench_x_gold_O0_L2_topk3', 'results.jsonl'),
      jsonl([{
        experiment_id: 'bench_x_gold_O0_L2_topk3', test_case: 'tprog', opt: 'O0', dwarf_function_id: 'cu0x0:die0x20',
        ghidra_func_id: GHIDRA_ID, model: 'vendor/model-a',
        metadata: { predictions: [{ name: 'first' }, { name: '' }, { name: 'third' }], parse_ok: true, parse_error: null },
      }]),
    );
    const b = build(dir);
    expect(b.predictions.by_key['tprog|O0|cu0x0:die0x20']!['vendor/model-a']!.names).toEqual(['first', '', 'third']);
    expect(b.provenance.counts).toMatchObject({ predictions_with_three_names: 0, predictions_with_an_empty_name: 1 });
  });

  it('records provenance: root, versions, counts, time, and why the repo is missing', () => {
    const b = build();
    expect(b.provenance.artifact_root).toBe(path.resolve(root));
    expect(b.provenance.generated_at).toBe('2026-11-23T00:00:00.000Z');
    expect(b.provenance.versions).toMatchObject({ join_oracles_to_ghidra_decompile: ['v1.2'], ghidra: ['12.0.3'], gcc: ['gcc 14.2.0'], oracle_dwarf: ['v0.1'], join_dwarf_ts: ['v0'] });
    expect(b.provenance.counts).toMatchObject({ programs: 1, functions: 8, tier_gold: 4, tier_none: 4, eligible_for_gold: 4, source_files: 2, ts_functions: 1, ts_functions_with_source_origin: 1 });
    expect(b.provenance.counts_by_level.O1).toEqual({ functions: 2, none: 1, eligible_for_gold: 1, GOLD: 1 });
    expect(b.provenance.artifact_timestamps).toEqual({ earliest: '2026-02-15T14:00:00+00:00', latest: '2026-02-15T16:00:00+00:00' });
    expect(b.provenance.pipeline_repo).toBeNull();
    expect(b.provenance.notes.join('\n')).toContain('Pipeline repo commit not recorded: fixture');
    expect(b.policy).toEqual({ joiner_version: 'v1.2', tier_requires_name: false });
  });

  it('produces a bundle the gate module agrees with', () => {
    expect(checkParity(build()).mismatches).toEqual([]);
  });
});

describe('buildBundle refuses input it does not understand', () => {
  it('a row with a missing field', () => {
    const dir = variantTree('missing-field', {
      mutateRows: (_opt, rows) => rows.map(({ cyclomatic: _dropped, ...rest }) => rest),
    });
    expect(() => build(dir)).toThrow(/missing: cyclomatic/);
  });

  it('a row with an unknown field', () => {
    const dir = variantTree('extra-field', { mutateRows: (_opt, rows) => rows.map((r) => ({ ...r, surprise: 1 })) });
    expect(() => build(dir)).toThrow(/unexpected: surprise/);
  });

  it('a row with an unknown tier', () => {
    const dir = variantTree('bad-tier', { mutateRows: (_opt, rows) => rows.map((r) => ({ ...r, confidence_tier: 'PLATINUM' })) });
    expect(() => build(dir)).toThrow(/unknown tier "PLATINUM"/);
  });

  it('two rows with the same function id', () => {
    const dir = variantTree('duplicate', { mutateRows: (_opt, rows) => [...rows, rows[1]!] });
    expect(() => build(dir)).toThrow(/Duplicate function key/);
  });

  it('a row filed under the wrong level', () => {
    const dir = variantTree('wrong-level', { mutateRows: (opt, rows) => (opt === 'O3' ? rows.map((r) => ({ ...r, opt: 'O2' })) : rows) });
    expect(() => build(dir)).toThrow(/claims to be tprog\/O2/);
  });

  it('a joiner version whose tier rule it does not know', () => {
    const dir = variantTree('future-joiner', { joinerVersion: 'v9.9' });
    expect(() => build(dir)).toThrow(/Unknown joiner version v9\.9/);
  });

  it('a join report without a joiner version', () => {
    const dir = variantTree('no-joiner', {});
    write(path.join(dir, 'synthetic', 'tprog', 'O2', 'stripped', 'join_oracles_ghidra', 'join_report.json'), { timestamp: 'x' });
    expect(() => build(dir)).toThrow(/tprog\/O2 join_report\.joiner_version: expected a string/);
  });

  it('a verdict, match kind or reject reason outside the pipeline\'s enums', () => {
    const base = storedRow('O0', 'x');
    expect(() => validateStoredRow({ ...base, align_verdict: 'Match' }, 'row')).toThrow(/align_verdict: unknown value "Match"/);
    expect(() => validateStoredRow({ ...base, dwarf_oracle_verdict: 'OK' }, 'row')).toThrow(/dwarf_oracle_verdict: unknown value/);
    expect(() => validateStoredRow({ ...base, ghidra_match_kind: 'JOINED' }, 'row')).toThrow(/ghidra_match_kind: unknown value/);
    expect(() => validateStoredRow({ ...base, cfg_completeness: 'FULL' }, 'row')).toThrow(/cfg_completeness: unknown value/);
    expect(() => validateStoredRow({ ...base, hc_reject_reason: 'TOO_SMALL' }, 'row')).toThrow(/hc_reject_reason: unknown value/);
    expect(validateStoredRow({ ...base, cfg_completeness: 'MEDIUM', hc_reject_reason: 'CFG_LOW' }, 'row')).toBeTruthy();
  });

  it('a prediction whose parse flag is not a boolean', () => {
    const dir = variantTree('bad-parse-flag', {});
    write(
      path.join(dir, 'results', 'llm', 'bench_x_gold_O0_L2_topk3', 'results.jsonl'),
      jsonl([{
        experiment_id: 'e', test_case: 'tprog', opt: 'O0', dwarf_function_id: 'cu0x0:die0x20', ghidra_func_id: GHIDRA_ID,
        model: 'm', metadata: { predictions: [{ name: 'a' }], parse_ok: 'true' },
      }]),
    );
    expect(() => build(dir)).toThrow(/parse_ok: expected a boolean, got "true"/);
  });

  it('two translation units whose .i files share a basename', () => {
    const dir = variantTree('i-collision', {});
    const other = TS_ID.replace('/preprocess/main.i', '/preprocess/sub/main.i');
    write(path.join(dir, 'synthetic', 'tprog', 'oracle_ts', 'oracle_ts_functions.json'), {
      functions: [TS_ID, other].map((id) => ({
        ts_func_id: id, name: 'add', verdict: 'ACCEPT', reasons: [], context_hash: 'hash1',
        start_line: 5, end_line: 7, start_byte: I_HEAD.length, end_byte: I_HEAD.length + FN_TEXT.length,
      })),
    });
    expect(() => build(dir)).toThrow(/share the basename main\.i/);
  });

  it('a translation-unit name that is a path, which would be read from outside the tree', () => {
    // On Windows a ts_func_id without "/" but with "..\" segments would resolve outside preprocess/.
    const dir = variantTree('i-traversal', {});
    write(path.join(dir, 'synthetic', 'tprog', 'oracle_ts', 'oracle_ts_functions.json'), {
      functions: [{
        ts_func_id: '..\\..\\..\\outside.txt:0:1:hash1', name: 'add', verdict: 'ACCEPT', reasons: [], context_hash: 'hash1',
        start_line: 0, end_line: 0, start_byte: 0, end_byte: 1,
      }],
    });
    write(path.join(dir, 'outside.txt'), 'secret');
    expect(() => build(dir)).toThrow(/is not a plain file name/);
  });

  it('a JSON file whose top level is not an object', () => {
    const dir = variantTree('array-root', {});
    write(path.join(dir, 'synthetic', 'tprog', 'build_receipt.json'), '[]');
    expect(() => build(dir)).toThrow(/build_receipt\.json: expected a JSON object/);
  });

  it('a directory that is not an artifact root', () => {
    expect(() => build(path.join(work, 'nowhere'))).toThrow(/not an artifact root/);
  });

  it('a value of the wrong type in a gate input', () => {
    expect(() => validateStoredRow({ ...storedRow('O0', 'x'), pc_overlap_ratio: '0.9' }, 'row')).toThrow(/pc_overlap_ratio: expected a number/);
    expect(() => validateStoredRow({ ...storedRow('O0', 'x'), eligible_for_gold: 1 }, 'row')).toThrow(/eligible_for_gold: expected a boolean/);
  });
});

describe('replay overlay', () => {
  function overlayFile(name: string, levels: readonly string[] = LEVELS): string {
    return writeOverlay(path.join(work, `${name}.json`), levels);
  }
  it('replaces joined rows and alignment, keeps stored Ghidra output, and says so', () => {
    const overlay = readReplayOverlay(overlayFile('overlay'));
    const b = buildBundle({ artifactRoot: root, dataset: { ...DATASET, kind: 'in-memory-replay' }, overlay, pipelineRepo: null });
    const row = b.functions.find((r) => r.key === 'tprog|O1|cu0x0:die0x20')!;
    expect(row.dwarf_function_name).toBe('add_fixed');
    expect(row.pc_overlap_ratio).toBe(1);
    expect(b.decompiled[row.key]!.c_raw).toContain('FUN_00401000');
    expect(b.policy).toEqual({ joiner_version: 'v1.3', tier_requires_name: true });
    expect(b.provenance.replay).toMatchObject({ pickle_path: 'C:/x/final.pkl', replay_meta: { pyelftools: '0.32' } });
    expect(b.provenance.versions.oracle_dwarf).toEqual(['v0.2']);
    expect(b.provenance.notes.join('\n')).toContain('come from the replay overlay');
  });

  it('stops when the overlay does not cover a binary of the tree', () => {
    const overlay = readReplayOverlay(overlayFile('partial', ['O0', 'O1']));
    expect(() => buildBundle({ artifactRoot: root, dataset: DATASET, overlay, pipelineRepo: null })).toThrow(/no rows or no alignment for tprog\|O2/);
  });

  it('rejects a file that is not an overlay', () => {
    const file = path.join(work, 'not-overlay.json');
    write(file, { format: 'something-else', version: 1 });
    expect(() => readReplayOverlay(file)).toThrow(/not a reforge-lab-replay-overlay v1 file/);
    write(file, '{ not json');
    expect(() => readReplayOverlay(file)).toThrow(/Invalid JSON in replay overlay/);
  });

  it('rejects an overlay that lacks a part, rather than reading it as empty', () => {
    const complete = JSON.parse(readFileSync(overlayFile('complete'), 'utf8')) as Record<string, unknown>;
    const without = (field: string) => {
      const file = path.join(work, `overlay-without-${field}.json`);
      const { [field]: _dropped, ...rest } = complete;
      write(file, rest);
      return file;
    };
    expect(() => readReplayOverlay(without('binaries_with_invariant_violations'))).toThrow(/binaries_with_invariant_violations/);
    expect(() => readReplayOverlay(without('oracle_versions'))).toThrow(/"oracle_versions" is missing/);
    expect(() => readReplayOverlay(without('join_reports'))).toThrow(/"join_reports" is missing/);
    expect(() => readReplayOverlay(without('alignment'))).toThrow(/"alignment" is missing/);
  });
});

describe('resolveSourceFile', () => {
  const program = {
    test_case: 't',
    ts_functions: [],
    source_files: [{ path: 'util.h', text: 'top' }, { path: 'src/util.h', text: 'nested' }, { path: 'a/b.c', text: 'sub' }],
  };

  it('prefers the longest path below /src/', () => {
    expect(resolveSourceFile(program, '/tmp/build/t/src/util.h')!.text).toBe('top');
    expect(resolveSourceFile(program, '/tmp/build/t/src/src/util.h')!.text).toBe('nested');
    expect(resolveSourceFile(program, '/tmp/build/t/src/a/b.c')!.text).toBe('sub');
  });

  it('returns null outside the program\'s sources', () => {
    expect(resolveSourceFile(program, '/usr/include/util.h')).toBeNull();
    expect(resolveSourceFile(program, '/tmp/build/t/src/missing.c')).toBeNull();
    expect(resolveSourceFile(program, null)).toBeNull();
  });
});

describe('exported bundles (real data)', () => {
  const ids = configuredDatasetIds();

  it('include every configured dataset (run npm run export otherwise)', () => {
    assertExported(loadIndex(), ids);
    expect(loadIndex().datasets.map((d) => d.id)).toEqual(ids);
  });

  it.each(ids)('%s was written by this version of the exporter', (id) => {
    expect(loadBundle(id).provenance.exporter_version).toBe(EXPORTER_VERSION);
  });

  it.each(ids)('%s: counts, provenance and internal consistency', (id) => {
    const b = loadBundle(id);
    const c = b.provenance.counts;
    expect(c).toMatchObject({ programs: 15, functions: 1792, alignment_pairs: 702, alignment_non_targets: 1090, ts_functions: 260, predictions: 4837, prediction_models: 7, experiments: 77 });
    expect(c.rows_without_alignment_entry).toBe(0);
    expect(c.rows_disagreeing_with_alignment_entry).toBe(0);
    expect(c.predictions_without_function_row).toBe(0);
    expect(c.predictions_for_other_ghidra_function).toBe(0);
    expect(c.alignment_ids_listed_as_pair_and_non_target).toBe(0);
    // 4,835 predictions carry three names; two failed to parse, one of them with an empty name.
    expect(c).toMatchObject({ predictions_with_three_names: 4835, predictions_parse_failed: 2, predictions_with_an_empty_name: 1 });
    expect(b.provenance.pipeline_repo?.commit).toMatch(/^[0-9a-f]{40}$/);
    expect(b.dataset.limitations.length).toBeGreaterThanOrEqual(2);
    // Every joined row has decompiled C; every prediction names a known row.
    for (const row of b.functions) {
      expect(row.ghidra_func_id !== null, row.key).toBe(b.decompiled[row.key] !== undefined);
    }
    const keys = new Set(b.functions.map((r) => r.key));
    for (const key of Object.keys(b.predictions.by_key)) expect(keys.has(key)).toBe(true);
  });

  it.each(ids)('%s: every Tree-sitter function maps back to a source file that contains it', (id) => {
    const b = loadBundle(id);
    const unresolved: string[] = [];
    for (const program of b.programs) {
      for (const fn of program.ts_functions) {
        const file = fn.origin ? resolveSourceFile(program, fn.origin.file) : null;
        const lines = file ? file.text.split('\n').slice(fn.origin!.start_line - 1, fn.origin!.end_line).join('\n') : '';
        if (!file || fn.name === null || !lines.includes(fn.name)) unresolved.push(`${program.test_case}:${fn.name}`);
      }
    }
    expect(unresolved).toEqual([]);
  });

  it('published and replay differ only where the fix branch says they do', () => {
    const a = loadBundle('published');
    const b = loadBundle('fix-replay');
    const byKey = new Map(b.functions.map((r) => [r.key, r]));
    expect(byKey.size).toBe(a.functions.length);
    let tierChanges = 0;
    let named = 0;
    for (const row of a.functions) {
      const other = byKey.get(row.key);
      expect(other, row.key).toBeDefined();
      if (other!.confidence_tier !== row.confidence_tier) tierChanges += 1;
      if (row.dwarf_function_name === null && other!.dwarf_function_name !== null) named += 1;
    }
    expect(tierChanges).toBe(74); // FIX_BRANCH_STATUS.md §6
    expect(named).toBe(39);
    expect(a.policy.joiner_version).toBe('v1.2');
    expect(b.policy.joiner_version).toBe('v1.3');
    expect(b.provenance.replay).not.toBeNull();
    expect(a.provenance.replay).toBeNull();
  });
});
