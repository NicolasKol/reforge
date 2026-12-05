/** A small artifact tree in a temp directory: every input the exporter reads. Shared by the exporter and CLI tests. */
import { mkdirSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import { LEVELS } from '../src/core/bundle.ts';
import { OVERLAY_FORMAT } from '../tools/exporter.ts';
import type { DatasetInfo, StoredJoinedRow } from '../src/core/bundle.ts';

export const DATASET: DatasetInfo = { id: 'fixture', label: 'Fixture', kind: 'published-artifacts', limitations: ['none'] };
export const SRC = '/tmp/reforge_builds/tprog/src/main.c';
export const SHA = 'ab'.repeat(32);
export const GHIDRA_ID = `${SHA}:4198400`;

export const MAIN_C = '#include <stdio.h>\n\nint add(int a, int b) {\n    return a + b;\n}\n';
export const I_HEAD = [
  `# 1 "${SRC}"`,
  '# 1 "<built-in>"',
  '# 1 "/usr/include/stdio.h" 1 3 4',
  'int printf(const char *, ...);',
  `# 3 "${SRC}" 2`,
  '',
].join('\n');
export const FN_TEXT = 'int add(int a, int b) {\n    return a + b;\n}';
export const MAIN_I = `${I_HEAD}${FN_TEXT}\n`;
export const TS_ID = `/files/artifacts/synthetic/tprog/preprocess/main.i:${I_HEAD.length}:${I_HEAD.length + FN_TEXT.length}:hash1`;

export function storedRow(opt: string, id: string, overrides: Partial<StoredJoinedRow> = {}): StoredJoinedRow {
  return {
    binary_sha256: SHA, job_id: 'job', test_case: 'tprog', opt, variant: 'debug',
    builder_profile_id: 'p', ghidra_binary_sha256: SHA, ghidra_variant: 'stripped',
    dwarf_function_id: id, dwarf_function_name: 'add', dwarf_function_name_norm: 'add',
    decl_file: SRC, decl_line: 3, decl_column: 5, low_pc: 4198400, high_pc: 4198420,
    dwarf_total_range_bytes: 20, dwarf_oracle_verdict: 'ACCEPT',
    align_verdict: 'MATCH', align_overlap_ratio: 1, align_gap_count: 0, align_n_candidates: 1,
    quality_weight: 1, align_reason_tags: ['UNIQUE_BEST'],
    ghidra_match_kind: 'JOINED_STRONG', ghidra_func_id: GHIDRA_ID, ghidra_entry_va: 4198400,
    ghidra_name: 'FUN_00401000', decompile_status: 'OK', cfg_completeness: 'HIGH',
    bb_count: 1, edge_count: 0, warning_tags: [], goto_count: 0, loc_decompiled: 5,
    temp_var_count: 0, placeholder_type_rate: 0, cyclomatic: 1, asm_insn_count: 6,
    insn_to_c_ratio: 1.2, has_indirect_jumps: false, total_vars_in_func: 2,
    pc_overlap_bytes: 19, pc_overlap_ratio: 0.95, n_near_ties: 0, join_warnings: [],
    n_dwarf_funcs_per_ghidra_func: 1, is_high_confidence: true, is_aux_function: false,
    is_import_proxy: false, is_external_block: false, is_non_target: false, is_thunk: false,
    fat_function_multi_dwarf: false, eligible_for_join: true, eligible_for_gold: true,
    exclusion_reason: null, confidence_tier: 'GOLD', hc_reject_reason: null,
    upstream_collapse_reason: null, decompiler_quality_flags: [],
    ...overrides,
  };
}

export function declarationRow(opt: string): StoredJoinedRow {
  return storedRow(opt, 'cu0x0:die0x10', {
    dwarf_function_name: 'printf', dwarf_function_name_norm: 'printf',
    decl_file: '/usr/include/stdio.h', decl_line: 363, decl_column: 12, low_pc: null, high_pc: null,
    dwarf_total_range_bytes: 0, dwarf_oracle_verdict: 'REJECT', align_verdict: 'NON_TARGET',
    align_overlap_ratio: null, align_gap_count: null, align_n_candidates: null, quality_weight: 0,
    align_reason_tags: ['DECLARATION_ONLY'], ghidra_match_kind: 'NO_RANGE', ghidra_func_id: null,
    ghidra_entry_va: null, ghidra_name: null, decompile_status: null, cfg_completeness: null,
    bb_count: null, edge_count: null, pc_overlap_bytes: 0, pc_overlap_ratio: 0,
    is_high_confidence: false, eligible_for_join: false, eligible_for_gold: false,
    exclusion_reason: 'NO_RANGE', confidence_tier: '', hc_reject_reason: 'ORACLE_NOT_ACCEPT',
    upstream_collapse_reason: 'NO_DWARF_RANGE', n_dwarf_funcs_per_ghidra_func: 0,
  });
}

export function alignmentDoc() {
  return {
    joiner_version: 'v0',
    pairs: [
      {
        dwarf_function_id: 'cu0x0:die0x20', verdict: 'MATCH', reasons: ['UNIQUE_BEST'],
        overlap_count: 3, total_count: 3, overlap_ratio: 1, gap_count: 0, best_ts_func_id: TS_ID,
        candidates: [
          { ts_func_id: TS_ID, tu_path: '/files/artifacts/synthetic/tprog/preprocess/main.i', function_name: 'add', context_hash: 'hash1', overlap_count: 3, overlap_ratio: 1, gap_count: 0 },
        ],
      },
    ],
    non_targets: [{ dwarf_function_id: 'cu0x0:die0x10', dwarf_verdict: 'REJECT', dwarf_reasons: ['DECLARATION_ONLY'], name: 'printf' }],
  };
}

export function write(file: string, content: unknown): void {
  mkdirSync(path.dirname(file), { recursive: true });
  writeFileSync(file, typeof content === 'string' ? content : JSON.stringify(content));
}

export function jsonl(rows: unknown[]): string {
  return `${rows.map((r) => JSON.stringify(r)).join('\n')}\n`;
}

export interface TreeOptions {
  joinerVersion?: string;
  mutateRows?: (opt: string, rows: Record<string, unknown>[]) => Record<string, unknown>[];
}

export function makeTree(root: string, options: TreeOptions = {}): void {
  const tc = path.join(root, 'synthetic', 'tprog');
  write(path.join(tc, 'build_receipt.json'), { toolchain: { gcc_version: 'gcc 14.2.0' }, builder: { name: 'builder_synth_v2' } });
  write(path.join(tc, 'src', 'main.c'), MAIN_C);
  write(path.join(tc, 'src', 'inc', 'util.h'), '#define TWO 2\n');
  write(path.join(tc, 'preprocess', 'main.i'), MAIN_I);
  write(path.join(tc, 'oracle_ts', 'oracle_ts_functions.json'), {
    functions: [
      { ts_func_id: TS_ID, name: 'add', verdict: 'ACCEPT', reasons: [], context_hash: 'hash1', start_line: 5, end_line: 7, start_byte: I_HEAD.length, end_byte: I_HEAD.length + FN_TEXT.length },
    ],
  });
  write(path.join(tc, 'oracle_ts', 'oracle_ts_report.json'), { oracle_version: 'v0', tu_reports: [{ parser: 'tree-sitter==0.25.2; tree-sitter-c==0.24.1' }] });
  for (const opt of LEVELS) {
    const level = path.join(tc, opt);
    write(path.join(level, 'debug', 'oracle', 'oracle_report.json'), { oracle_version: 'v0.1', timestamp: `2026-02-15T14:0${opt[1]}:00+00:00` });
    write(path.join(level, 'debug', 'join_dwarf_ts', 'alignment_pairs.json'), alignmentDoc());
    write(path.join(level, 'stripped', 'ghidra_decompile', 'report.json'), { ghidra_version: '12.0.3', analyzer_version: 'v1', timestamp: '2026-02-15T15:00:00+00:00' });
    write(
      path.join(level, 'stripped', 'ghidra_decompile', 'functions.jsonl'),
      jsonl([{ function_id: GHIDRA_ID, name: 'FUN_00401000', entry_hex: '0x00401000', body_start_va: 4198400, body_end_va: 4198419, size_bytes: 20, c_line_count: 5, verdict: 'OK', warnings: [], c_raw: 'int FUN_00401000(int a,int b)\n{\n  return a + b;\n}\n' }]),
    );
    let rows: Record<string, unknown>[] = [
      { ...declarationRow(opt) },
      // One level carries a mixed-case name: the stable key must lower-case it, the row must not.
      { ...storedRow(opt, 'cu0x0:die0x20', opt === 'O3' ? { dwarf_function_name: 'Add' } : {}) },
    ];
    if (options.mutateRows) rows = options.mutateRows(opt, rows);
    write(path.join(level, 'stripped', 'join_oracles_ghidra', 'joined_functions.jsonl'), jsonl(rows));
    write(path.join(level, 'stripped', 'join_oracles_ghidra', 'join_report.json'), { joiner_version: options.joinerVersion ?? 'v1.2', timestamp: '2026-02-15T16:00:00+00:00' });
  }
  const prediction = (model: string, id: string, names: string[], parseOk = true) => ({
    experiment_id: 'bench_x_gold_O0_L2_topk3', test_case: 'tprog', opt: 'O0', dwarf_function_id: id,
    ghidra_func_id: GHIDRA_ID, model, predicted_name: names[0] ?? '',
    metadata: { predictions: names.map((name) => ({ name, confidence: 0.5 })), parse_ok: parseOk, parse_error: parseOk ? null : 'empty_response' },
  });
  write(
    path.join(root, 'results', 'llm', 'bench_x_gold_O0_L2_topk3', 'results.jsonl'),
    jsonl([
      prediction('vendor/model-a', 'cu0x0:die0x20', ['add_ints', 'sum_two', 'add']),
      prediction('vendor/model-b', 'cu0x0:die0x20', [''], false),
      prediction('vendor/model-a', 'cu0x9:die0x99', ['orphan', 'x', 'y']),
    ]),
  );
}
/** A replay overlay covering the given levels of the fixture tree; returns the file. */
export function writeOverlay(file: string, levels: readonly string[] = LEVELS): string {
  const replayRow = (opt: string) =>
    storedRow(opt, 'cu0x0:die0x20', { pc_overlap_bytes: 20, pc_overlap_ratio: 1, dwarf_function_name: 'add_fixed', dwarf_function_name_norm: 'add_fixed' });
  write(file, {
    format: OVERLAY_FORMAT,
    version: 1,
    converted_at: '2026-11-23T11:00:00+00:00',
    source: { pickle_path: 'C:/x/final.pkl', pickle_sha256: 'cd'.repeat(32), pickle_bytes: 1, pickle_mtime: '2026-11-23T10:00:00+00:00' },
    replay_meta: { tree: 'C:/repo', pyelftools: '0.32' },
    joined: levels.flatMap((opt) => [declarationRow(opt), replayRow(opt)]),
    alignment: Object.fromEntries(levels.map((opt) => [`tprog|${opt}`, alignmentDoc()])),
    join_reports: Object.fromEntries(levels.map((opt) => [`tprog|${opt}`, { joiner_version: 'v1.3' }])),
    oracle_versions: ['v0.2'],
    binaries_with_invariant_violations: [],
  });
  return file;
}
