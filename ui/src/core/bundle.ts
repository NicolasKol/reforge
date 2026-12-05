/**
 * Bundle schema: the one JSON file per dataset that the exporter writes and
 * the app loads. Shared by tools/ (Node) and src/ (browser), so this file must
 * stay free of runtime dependencies on either environment.
 *
 * Row fields keep the pipeline's own snake_case names so that a value seen in
 * the interface can be looked up unchanged in joined_functions.jsonl. The only
 * exporter-derived fields on a row are `key` and `stable_key`.
 */

export const BUNDLE_SCHEMA_VERSION = 1;

export const LEVELS = ['O0', 'O1', 'O2', 'O3'] as const;
export type Level = (typeof LEVELS)[number];

export type Tier = 'GOLD' | 'SILVER' | 'BRONZE' | '';
export const TIERS: readonly Tier[] = ['GOLD', 'SILVER', 'BRONZE', ''];

export type DatasetKind = 'published-artifacts' | 'in-memory-replay';

/** The 61 fields of one joined_functions.jsonl row (schema 0.3), verbatim. */
export interface StoredJoinedRow {
  // provenance
  binary_sha256: string;
  job_id: string;
  test_case: string;
  opt: string;
  variant: string;
  builder_profile_id: string;
  ghidra_binary_sha256: string;
  ghidra_variant: string;
  // DWARF identity
  dwarf_function_id: string;
  dwarf_function_name: string | null;
  dwarf_function_name_norm: string | null;
  decl_file: string | null;
  decl_line: number | null;
  decl_column: number | null;
  low_pc: number | null;
  high_pc: number | null;
  dwarf_total_range_bytes: number;
  dwarf_oracle_verdict: string;
  // alignment (stage 3)
  align_verdict: string | null;
  align_overlap_ratio: number | null;
  align_gap_count: number | null;
  align_n_candidates: number | null;
  quality_weight: number;
  align_reason_tags: string[];
  // Ghidra mapping
  ghidra_match_kind: string;
  ghidra_func_id: string | null;
  ghidra_entry_va: number | null;
  ghidra_name: string | null;
  // decompiler view
  decompile_status: string | null;
  cfg_completeness: string | null;
  bb_count: number | null;
  edge_count: number | null;
  warning_tags: string[];
  goto_count: number;
  loc_decompiled: number;
  temp_var_count: number;
  placeholder_type_rate: number;
  cyclomatic: number;
  asm_insn_count: number;
  insn_to_c_ratio: number;
  has_indirect_jumps: boolean;
  total_vars_in_func: number;
  // join diagnostics
  pc_overlap_bytes: number;
  pc_overlap_ratio: number;
  n_near_ties: number;
  join_warnings: string[];
  n_dwarf_funcs_per_ghidra_func: number;
  // tags
  is_high_confidence: boolean;
  is_aux_function: boolean;
  is_import_proxy: boolean;
  is_external_block: boolean;
  is_non_target: boolean;
  is_thunk: boolean;
  fat_function_multi_dwarf: boolean;
  // eligibility
  eligible_for_join: boolean;
  eligible_for_gold: boolean;
  exclusion_reason: string | null;
  // confidence
  confidence_tier: string;
  hc_reject_reason: string | null;
  upstream_collapse_reason: string | null;
  decompiler_quality_flags: string[];
}

/** Field names of StoredJoinedRow; the exporter rejects rows that deviate. */
export const STORED_ROW_FIELDS = [
  'binary_sha256', 'job_id', 'test_case', 'opt', 'variant', 'builder_profile_id',
  'ghidra_binary_sha256', 'ghidra_variant', 'dwarf_function_id', 'dwarf_function_name',
  'dwarf_function_name_norm', 'decl_file', 'decl_line', 'decl_column', 'low_pc', 'high_pc',
  'dwarf_total_range_bytes', 'dwarf_oracle_verdict', 'align_verdict', 'align_overlap_ratio',
  'align_gap_count', 'align_n_candidates', 'quality_weight', 'align_reason_tags',
  'ghidra_match_kind', 'ghidra_func_id', 'ghidra_entry_va', 'ghidra_name', 'decompile_status',
  'cfg_completeness', 'bb_count', 'edge_count', 'warning_tags', 'goto_count', 'loc_decompiled',
  'temp_var_count', 'placeholder_type_rate', 'cyclomatic', 'asm_insn_count', 'insn_to_c_ratio',
  'has_indirect_jumps', 'total_vars_in_func', 'pc_overlap_bytes', 'pc_overlap_ratio',
  'n_near_ties', 'join_warnings', 'n_dwarf_funcs_per_ghidra_func', 'is_high_confidence',
  'is_aux_function', 'is_import_proxy', 'is_external_block', 'is_non_target', 'is_thunk',
  'fat_function_multi_dwarf', 'eligible_for_join', 'eligible_for_gold', 'exclusion_reason',
  'confidence_tier', 'hc_reject_reason', 'upstream_collapse_reason', 'decompiler_quality_flags',
] as const satisfies readonly (keyof StoredJoinedRow)[];

export interface JoinedRow extends StoredJoinedRow {
  /** `${test_case}|${opt}|${dwarf_function_id}` — unique across the dataset. */
  key: string;
  /**
   * Cross-level identity: `${test_case}|${decl_file}|${decl_line}|${decl_column}|${name lower-cased}`.
   * null when the row has no name (then it has no declaration either and
   * cannot be followed across levels). NOT unique within a level: a `static
   * inline` header function compiled into several translation units has one
   * DWARF entry per unit under the same stable key.
   */
  stable_key: string | null;
}

export interface AlignmentCandidate {
  ts_func_id: string;
  tu_path: string;
  function_name: string | null;
  context_hash: string;
  overlap_count: number;
  overlap_ratio: number;
  gap_count: number;
}

/** One alignment_pairs.json entry, in stage-3 order (best candidate first). */
export interface AlignmentPair {
  kind: 'pair';
  verdict: string;
  reasons: string[];
  overlap_count: number;
  total_count: number;
  overlap_ratio: number;
  gap_count: number;
  best_ts_func_id: string | null;
  candidates: AlignmentCandidate[];
}

/** A DWARF function stage 3 never tried to align (oracle verdict REJECT). */
export interface AlignmentNonTarget {
  kind: 'non_target';
  dwarf_verdict: string;
  dwarf_reasons: string[];
}

export type AlignmentEntry = AlignmentPair | AlignmentNonTarget;

export interface SourceFile {
  /** Path relative to the program's src/ directory, forward slashes. */
  path: string;
  text: string;
}

/** Where a span of preprocessed (.i) text came from, via GCC line markers. */
export interface SourceOrigin {
  /** Path exactly as written in the line marker (same form as DWARF decl_file). */
  file: string;
  start_line: number;
  end_line: number;
}

/** One Tree-sitter function from oracle_ts_functions.json (source side). */
export interface TsFunction {
  ts_func_id: string;
  name: string | null;
  tu_path: string;
  verdict: string;
  reasons: string[];
  context_hash: string;
  /** 0-based line numbers in the preprocessed .i file. */
  start_line: number;
  end_line: number;
  start_byte: number;
  end_byte: number;
  /** The exact bytes Tree-sitter parsed (macros expanded). */
  text: string;
  /** null when no line of the span maps back to a single source file. */
  origin: SourceOrigin | null;
}

export interface Program {
  test_case: string;
  source_files: SourceFile[];
  ts_functions: TsFunction[];
}

export interface Decompiled {
  ghidra_func_id: string;
  name: string;
  entry_hex: string;
  /** Inclusive end (Ghidra getMaxAddress), as stored. */
  body_start_va: number | null;
  body_end_va: number | null;
  size_bytes: number | null;
  c_line_count: number | null;
  verdict: string;
  warnings: string[];
  c_raw: string | null;
}

/** Names one model proposed for one function. No scores are carried. */
export interface Prediction {
  experiment_id: string;
  /** Candidate names in the model's own order. An empty string is an empty answer at that rank. */
  names: string[];
  parse_ok: boolean;
  parse_error: string | null;
  /** The Ghidra function whose decompilation the model was shown. */
  ghidra_func_id: string | null;
}

export interface PipelineRepoInfo {
  path: string;
  commit: string;
  branch: string;
  /** Number of modified or untracked paths at export time. */
  dirty_paths: number;
}

export interface ReplayInfo {
  overlay_file: string;
  overlay_sha256: string;
  converted_at: string;
  pickle_path: string;
  pickle_sha256: string;
  /** The replay script's own record of what it ran with. */
  replay_meta: Record<string, unknown>;
}

export interface Provenance {
  generated_at: string;
  exporter_version: string;
  artifact_root: string;
  pipeline_repo: PipelineRepoInfo | null;
  replay: ReplayInfo | null;
  /** Distinct version strings found in the artifacts (or the replay). */
  versions: Record<string, string[]>;
  artifact_timestamps: { earliest: string | null; latest: string | null };
  counts: Record<string, number>;
  counts_by_level: Record<string, Record<string, number>>;
  /** Things the exporter measured and thinks a reader should know. */
  notes: string[];
}

export interface DatasetInfo {
  id: string;
  label: string;
  kind: DatasetKind;
  limitations: string[];
}

export interface Policy {
  /** join_oracles_to_ghidra_decompile JOINER_VERSION that produced the rows. */
  joiner_version: string;
  /** v1.3 withholds a tier from functions without a ground-truth name. */
  tier_requires_name: boolean;
}

export interface Bundle {
  schema_version: typeof BUNDLE_SCHEMA_VERSION;
  dataset: DatasetInfo;
  policy: Policy;
  provenance: Provenance;
  programs: Program[];
  functions: JoinedRow[];
  /** Keyed by JoinedRow.key; one entry per row. */
  alignment: Record<string, AlignmentEntry>;
  /** Keyed by JoinedRow.key; present when the row is mapped to a Ghidra function. */
  decompiled: Record<string, Decompiled>;
  predictions: {
    models: string[];
    /** JoinedRow.key → model → prediction. */
    by_key: Record<string, Record<string, Prediction>>;
  };
}

export interface DatasetIndexEntry {
  id: string;
  label: string;
  kind: DatasetKind;
  file: string;
  generated_at: string;
  functions: number;
}

export interface DatasetIndex {
  schema_version: typeof BUNDLE_SCHEMA_VERSION;
  datasets: DatasetIndexEntry[];
}

// ── Keys ────────────────────────────────────────────────────────────────────

export function functionKey(testCase: string, opt: string, dwarfFunctionId: string): string {
  return `${testCase}|${opt}|${dwarfFunctionId}`;
}

export function hasGroundTruthName(name: string | null | undefined): boolean {
  return (name ?? '').trim() !== '';
}

export function stableKey(row: {
  test_case: string;
  decl_file: string | null;
  decl_line: number | null;
  decl_column: number | null;
  dwarf_function_name: string | null;
}): string | null {
  if (!hasGroundTruthName(row.dwarf_function_name)) return null;
  return [
    row.test_case,
    row.decl_file ?? '',
    row.decl_line ?? '',
    row.decl_column ?? '',
    (row.dwarf_function_name ?? '').toLowerCase(),
  ].join('|');
}

/**
 * Resolve a DWARF decl_file or line-marker path to one of a program's source
 * files. The build copies sources to `<build dir>/src/<path>`, so a file
 * matches when the path ends in `/src/<its path>`; the longest such match
 * wins, which keeps `src/src/util.h` apart from `src/util.h`. Returns null for
 * system headers and anything else outside the program's own sources.
 */
export function resolveSourceFile(program: Program, filePath: string | null): SourceFile | null {
  if (!filePath) return null;
  let best: SourceFile | null = null;
  for (const file of program.source_files) {
    if (filePath.endsWith(`/src/${file.path}`) && (best === null || file.path.length > best.path.length)) {
      best = file;
    }
  }
  return best;
}

export function isLevel(value: string): value is Level {
  return (LEVELS as readonly string[]).includes(value);
}

export function asTier(value: string): Tier {
  if (value === 'GOLD' || value === 'SILVER' || value === 'BRONZE' || value === '') return value;
  throw new Error(`Unknown confidence tier: ${JSON.stringify(value)}`);
}
