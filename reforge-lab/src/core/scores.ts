/**
 * Scores schema: one `<dataset-id>.scores.json` per dataset, written by
 * tools/rescore.py next to the bundle, plus `scores-index.json`.
 *
 * Everything a chart needs is in the file: no statistic is computed in the
 * browser. Shares and rates are fractions in [0, 1], never percentages. A
 * statistic that does not exist (an interval over fewer than two values, a
 * test without non-zero differences) is null.
 *
 * Two kinds:
 *  - `stored-as-published`: the stored scores verbatim. `tier` is the tier of
 *    the experiment a prediction was collected in and `stable_key` is the
 *    stored metadata.stable_key, as the thesis notebook used them. These are
 *    NOT the bundle row's `confidence_tier` / `stable_key` (the stored key has
 *    an empty column slot, is an `_unstable_…` sentinel on rows scored against
 *    an empty name, and names another function on some rows). The known
 *    defects are counted in `provenance.counts` and described in the notes.
 *  - `rescored`: every stored prediction scored again with the pipeline scorer
 *    against the ground-truth name of this dataset's row; `tier` and
 *    `stable_key` are the bundle row's.
 *
 * Shared by tools/, tests/ and src/, so this file has no runtime dependency on
 * Node or the browser.
 */

import { LEVELS } from './bundle.ts';
import type { Level } from './bundle.ts';

export const SCORES_SCHEMA_VERSION = 1;

export const SCORES_KINDS = ['stored-as-published', 'rescored'] as const;
export type ScoresKind = (typeof SCORES_KINDS)[number];

/** A scored prediction always has a tier; untiered rows are unscorable. */
export const SCORED_TIERS = ['GOLD', 'SILVER', 'BRONZE'] as const;
export type ScoredTier = (typeof SCORED_TIERS)[number];

/**
 * `all_levels`: stable keys the model has a prediction for at all four levels
 * (the notebook's cohort, behind the published figure). `o0_o3`: present at
 * -O0 and -O3 (what the paper's text describes). `all_levels` is a subset.
 */
export const PAIRED_COHORTS = ['all_levels', 'o0_o3'] as const;
export type PairedCohort = (typeof PAIRED_COHORTS)[number];

export const UNSCORABLE_REASONS = ['no_function_row', 'no_ground_truth_name', 'no_tier'] as const;
export type UnscorableReason = (typeof UNSCORABLE_REASONS)[number];

export interface ScoreModel {
  /** Model id as in the bundle's `predictions.models`. */
  id: string;
  /** Display label of the thesis notebook. */
  label: string;
}

/** One scored prediction. `(key, model)` is unique. */
export interface ScoreRow {
  /** JoinedRow.key of the function the prediction was made for. */
  key: string;
  test_case: string;
  opt: Level;
  model: string;
  experiment_id: string;
  /** The tier the statistics use (see the kinds above). */
  tier: ScoredTier;
  /** Tier of the experiment that collected the prediction. */
  experiment_tier: ScoredTier;
  /**
   * The key the paired analysis uses (see the kinds above). An empty string or
   * a key starting with `_unstable` is left out of the pairing.
   */
  stable_key: string;
  /** The name the prediction was scored against; empty where the stored score had none. */
  ground_truth: string;
  /** Token F1 of the first candidate. */
  f1_top1: number;
  /** Best token F1 over the candidates (three, or one where the answer did not parse). */
  f1_topk: number;
  exact_top1: boolean;
  /** Any candidate is a normalised exact match. */
  exact_topk: boolean;
  /** 0-based index of the best candidate; the first one wins a tie. */
  best_index: number;
  /** f1_topk − f1_top1. */
  uplift: number;
}

/** A stored prediction a rescoring could not score. */
export interface UnscorablePrediction {
  key: string;
  model: string;
  experiment_id: string;
  reason: UnscorableReason;
}

/** A tiered function for which at least one model has no stored prediction. */
export interface MissingPrediction {
  key: string;
  test_case: string;
  opt: Level;
  dwarf_function_name: string | null;
  tier: ScoredTier;
  dwarf_total_range_bytes: number;
  models_missing: string[];
  /** True when no model at all has a prediction for it. */
  has_no_prediction: boolean;
}

/** Ranking-table columns for a set of predictions. Intervals are bootstrap 95 % intervals of the mean. */
export interface ScoreSummary {
  n: number;
  f1_mean: number;
  f1_ci_lo: number | null;
  f1_ci_hi: number | null;
  f1_median: number;
  /** Share of predictions with top-1 F1 > 0. */
  f1_nonzero_share: number;
  /** Exact-match rate of the first candidate. */
  exact_rate: number;
  topk_f1_mean: number;
  topk_f1_ci_lo: number | null;
  topk_f1_ci_hi: number | null;
  topk_f1_median: number;
  /** Exact-match rate over all candidates. */
  topk_exact_rate: number;
}

export interface ModelSummary extends ScoreSummary {
  model: string;
}
export interface ModelTierSummary extends ScoreSummary {
  model: string;
  tier: ScoredTier;
}
export interface ModelLevelSummary extends ScoreSummary {
  model: string;
  opt: Level;
}
export interface ModelLevelTierSummary extends ScoreSummary {
  model: string;
  opt: Level;
  tier: ScoredTier;
}

/** Paired -O0 → -O3 for one model and cohort. delta = F1 at O0 − F1 at O3; positive = worse at O3. */
export interface PairedResult {
  cohort: PairedCohort;
  model: string;
  n_pairs: number;
  mean_delta: number;
  ci_lo: number | null;
  ci_hi: number | null;
  median_delta: number;
  /** delta > 1e-12 */
  n_degraded: number;
  /** delta < −1e-12 */
  n_improved: number;
  /** |delta| ≤ 1e-12; includes the always-fail pairs. */
  n_unchanged: number;
  /** F1 is 0 at both levels. */
  n_always_fail: number;
  /** Wilcoxon signed-rank, one-sided (O0 > O3). */
  p_wilcoxon: number | null;
  /** Holm-adjusted over the models of this cohort. */
  p_holm: number | null;
  rank_biserial: number;
}

/** One function of one model in the `o0_o3` cohort; `at_all_levels` marks the `all_levels` subset. */
export interface PairedFunction {
  model: string;
  stable_key: string;
  /** Mean over the rows that share the key at that level (header functions have several). */
  f1_o0: number;
  f1_o3: number;
  at_all_levels: boolean;
}

export interface UpliftResult {
  model: string;
  n: number;
  /** Predictions whose best candidate is not the first. */
  n_improved: number;
  improved_share: number;
  mean_uplift: number;
  ci_lo: number | null;
  ci_hi: number | null;
  /** mean uplift / standard deviation of the uplift. */
  cohens_d: number | null;
  /** Wilcoxon signed-rank, one-sided (best-of-k > top-1); near-trivial, since best-of-k ≥ top-1 by construction. */
  p_wilcoxon: number | null;
  /** Holm-adjusted over the models. */
  p_holm: number | null;
  /** Predictions by index of their best candidate, index 0 first. */
  best_index_counts: number[];
}

/**
 * One step of a model's uplift ECDF: `cum_share` of its predictions have an
 * uplift ≤ `uplift`. Points are in ascending order per model and start at
 * uplift 0; draw them as a step function (value holds until the next point).
 */
export interface UpliftEcdfPoint {
  model: string;
  uplift: number;
  cum_share: number;
}

/** Per-program scoreboard columns. */
export interface ProgramStats {
  n: number;
  /** Distinct `stable_key` values among the rows (sentinel keys count). */
  n_stable_keys: number;
  f1_mean: number;
  f1_median: number;
  /** Share of predictions with top-1 F1 exactly 0. */
  f1_zero_share: number;
  exact_rate: number;
  topk_f1_mean: number;
  mean_uplift: number;
}
/** All models pooled. */
export interface ProgramSummary extends ProgramStats {
  test_case: string;
}
export interface ProgramModelSummary extends ProgramStats {
  test_case: string;
  model: string;
}

/** How many scored predictions moved from the tier they were collected under to the tier used here. */
export interface TierRelabel {
  experiment_tier: ScoredTier;
  tier: ScoredTier;
  n: number;
}

export interface ScoresStats {
  by_model: ModelSummary[];
  by_model_tier: ModelTierSummary[];
  /** Cells without predictions are absent. */
  by_model_level: ModelLevelSummary[];
  by_model_level_tier: ModelLevelTierSummary[];
  paired: PairedResult[];
  pairs: PairedFunction[];
  uplift: UpliftResult[];
  uplift_ecdf: UpliftEcdfPoint[];
  by_program: ProgramSummary[];
  by_program_model: ProgramModelSummary[];
  tier_relabel: TierRelabel[];
}

/** A check rescore.py ran before writing; the file is only written when `passed === of`. */
export interface ScoresCheck {
  name: string;
  description: string;
  passed: number;
  of: number;
}

export interface ScoresPipelineRepo {
  path: string;
  /** null when git could not be asked. */
  commit: string | null;
  branch: string | null;
  dirty: boolean | null;
  dirty_paths: number | null;
  /** The scorer, relative to the repo root, and the hash of the file that was imported. */
  scorer_file: string;
  scorer_sha256: string;
  /** Whether the scorer file differs from the commit. */
  scorer_modified: boolean | null;
}

export interface ScoresMethod {
  bootstrap_resamples: number;
  bootstrap_seed: number;
  bootstrap_interval: number;
  bootstrap: string;
  /** |x| ≤ this counts as zero in the paired counts. */
  zero_tolerance: number;
  paired_test: string;
  uplift_test: string;
  multiple_testing: string;
}

export interface ScoresProvenance {
  generated_at: string;
  rescore_version: string;
  /** data/scoring.py SCORER_VERSION of the imported scorer. */
  scorer_version: string;
  pipeline_repo: ScoresPipelineRepo;
  /** The bundle the scores belong to; `generated_at` must equal the bundle's own. */
  bundle: { file: string; sha256: string; generated_at: string; exporter_version: string };
  /** The stored scored_results.jsonl files: `sha256` is over the per-file hashes in directory order. */
  stored_scores: { root: string; experiments: number; rows: number; sha256: string };
  versions: { python: string; numpy: string; scipy: string; pandas: string };
  method: ScoresMethod;
  checks: ScoresCheck[];
  /**
   * Always present: stored_predictions, scored, unscorable (scored + unscorable
   * = stored_predictions), tiered_functions_without_any_prediction,
   * tiered_function_model_pairs_without_prediction. The rest depends on the kind.
   */
  counts: Record<string, number>;
  notes: string[];
}

export interface ScoresFile {
  schema_version: typeof SCORES_SCHEMA_VERSION;
  dataset_id: string;
  kind: ScoresKind;
  provenance: ScoresProvenance;
  /** In the notebook's order (by label). */
  models: ScoreModel[];
  rows: ScoreRow[];
  /** Empty for `stored-as-published`. */
  unscorable: UnscorablePrediction[];
  missing_predictions: MissingPrediction[];
  stats: ScoresStats;
}

export interface ScoresIndexEntry {
  id: string;
  kind: ScoresKind;
  file: string;
  generated_at: string;
  /** `provenance.generated_at` of the bundle the scores were made from. */
  bundle_generated_at: string;
  scorer_version: string;
  rows: number;
  unscorable: number;
}

export interface ScoresIndex {
  schema_version: typeof SCORES_SCHEMA_VERSION;
  datasets: ScoresIndexEntry[];
}

// ── Runtime validation ──────────────────────────────────────────────────────
//
// A check throws with the path of the offending value. Object checks require
// exactly the schema's fields, so a renamed or dropped statistic fails here
// and not as an empty chart.

type Check = (value: unknown, where: string) => void;
type Spec<T> = { readonly [K in keyof T]-?: Check };

function fail(where: string, expected: string, value: unknown): never {
  throw new Error(`${where}: expected ${expected}, got ${JSON.stringify(value) ?? String(value)}`);
}

const text: Check = (v, w) => {
  if (typeof v !== 'string') fail(w, 'a string', v);
};
const flag: Check = (v, w) => {
  if (typeof v !== 'boolean') fail(w, 'a boolean', v);
};
const real: Check = (v, w) => {
  if (typeof v !== 'number' || !Number.isFinite(v)) fail(w, 'a finite number', v);
};
const unit: Check = (v, w) => {
  if (typeof v !== 'number' || !(v >= 0 && v <= 1)) fail(w, 'a number between 0 and 1', v);
};
const count: Check = (v, w) => {
  if (typeof v !== 'number' || !Number.isInteger(v) || v < 0) fail(w, 'a non-negative integer', v);
};

function orNull(check: Check): Check {
  return (v, w) => {
    if (v !== null) check(v, w);
  };
}

function oneOf(values: readonly string[]): Check {
  return (v, w) => {
    if (typeof v !== 'string' || !values.includes(v)) fail(w, `one of ${values.join(', ')}`, v);
  };
}

function listOf(check: Check): Check {
  return (v, w) => {
    if (!Array.isArray(v)) fail(w, 'an array', v);
    (v as unknown[]).forEach((item, i) => check(item, `${w}[${i}]`));
  };
}

function mapOf(check: Check): Check {
  return (v, w) => {
    if (v === null || typeof v !== 'object' || Array.isArray(v)) fail(w, 'an object', v);
    for (const [key, item] of Object.entries(v as Record<string, unknown>)) check(item, `${w}.${key}`);
  };
}

function shape<T>(spec: Spec<T>): Check {
  const fields = Object.keys(spec);
  const checks = spec as Record<string, Check>;
  return (v, w) => {
    if (v === null || typeof v !== 'object' || Array.isArray(v)) fail(w, 'an object', v);
    const obj = v as Record<string, unknown>;
    const missing = fields.filter((f) => !(f in obj));
    const extra = Object.keys(obj).filter((k) => !(k in checks));
    if (missing.length > 0 || extra.length > 0) {
      throw new Error(
        `${w}: fields do not match the scores schema ` +
          `(missing: ${missing.join(', ') || 'none'}; unexpected: ${extra.join(', ') || 'none'})`,
      );
    }
    for (const f of fields) checks[f]!(obj[f], `${w}.${f}`);
  };
}

const level = oneOf(LEVELS);
const tier = oneOf(SCORED_TIERS);
const kind = oneOf(SCORES_KINDS);

const SUMMARY: Spec<ScoreSummary> = {
  n: count,
  f1_mean: unit,
  f1_ci_lo: orNull(unit),
  f1_ci_hi: orNull(unit),
  f1_median: unit,
  f1_nonzero_share: unit,
  exact_rate: unit,
  topk_f1_mean: unit,
  topk_f1_ci_lo: orNull(unit),
  topk_f1_ci_hi: orNull(unit),
  topk_f1_median: unit,
  topk_exact_rate: unit,
};

const PROGRAM: Spec<ProgramStats> = {
  n: count,
  n_stable_keys: count,
  f1_mean: unit,
  f1_median: unit,
  f1_zero_share: unit,
  exact_rate: unit,
  topk_f1_mean: unit,
  mean_uplift: unit,
};

const STATS: Spec<ScoresStats> = {
  by_model: listOf(shape<ModelSummary>({ model: text, ...SUMMARY })),
  by_model_tier: listOf(shape<ModelTierSummary>({ model: text, tier, ...SUMMARY })),
  by_model_level: listOf(shape<ModelLevelSummary>({ model: text, opt: level, ...SUMMARY })),
  by_model_level_tier: listOf(shape<ModelLevelTierSummary>({ model: text, opt: level, tier, ...SUMMARY })),
  paired: listOf(
    shape<PairedResult>({
      cohort: oneOf(PAIRED_COHORTS),
      model: text,
      n_pairs: count,
      mean_delta: real,
      ci_lo: orNull(real),
      ci_hi: orNull(real),
      median_delta: real,
      n_degraded: count,
      n_improved: count,
      n_unchanged: count,
      n_always_fail: count,
      p_wilcoxon: orNull(unit),
      p_holm: orNull(unit),
      rank_biserial: real,
    }),
  ),
  pairs: listOf(
    shape<PairedFunction>({ model: text, stable_key: text, f1_o0: unit, f1_o3: unit, at_all_levels: flag }),
  ),
  uplift: listOf(
    shape<UpliftResult>({
      model: text,
      n: count,
      n_improved: count,
      improved_share: unit,
      mean_uplift: unit,
      ci_lo: orNull(unit),
      ci_hi: orNull(unit),
      cohens_d: orNull(real),
      p_wilcoxon: orNull(unit),
      p_holm: orNull(unit),
      best_index_counts: listOf(count),
    }),
  ),
  uplift_ecdf: listOf(shape<UpliftEcdfPoint>({ model: text, uplift: unit, cum_share: unit })),
  by_program: listOf(shape<ProgramSummary>({ test_case: text, ...PROGRAM })),
  by_program_model: listOf(shape<ProgramModelSummary>({ test_case: text, model: text, ...PROGRAM })),
  tier_relabel: listOf(shape<TierRelabel>({ experiment_tier: tier, tier, n: count })),
};

const PROVENANCE: Spec<ScoresProvenance> = {
  generated_at: text,
  rescore_version: text,
  scorer_version: text,
  pipeline_repo: shape<ScoresPipelineRepo>({
    path: text,
    commit: orNull(text),
    branch: orNull(text),
    dirty: orNull(flag),
    dirty_paths: orNull(count),
    scorer_file: text,
    scorer_sha256: text,
    scorer_modified: orNull(flag),
  }),
  bundle: shape<ScoresProvenance['bundle']>({ file: text, sha256: text, generated_at: text, exporter_version: text }),
  stored_scores: shape<ScoresProvenance['stored_scores']>({ root: text, experiments: count, rows: count, sha256: text }),
  versions: shape<ScoresProvenance['versions']>({ python: text, numpy: text, scipy: text, pandas: text }),
  method: shape<ScoresMethod>({
    bootstrap_resamples: count,
    bootstrap_seed: count,
    bootstrap_interval: unit,
    bootstrap: text,
    zero_tolerance: real,
    paired_test: text,
    uplift_test: text,
    multiple_testing: text,
  }),
  checks: listOf(shape<ScoresCheck>({ name: text, description: text, passed: count, of: count })),
  counts: mapOf(count),
  notes: listOf(text),
};

const FILE: Spec<ScoresFile> = {
  schema_version: (v, w) => {
    if (v !== SCORES_SCHEMA_VERSION) {
      fail(w, `scores schema version ${SCORES_SCHEMA_VERSION} (run tools/rescore.py again)`, v);
    }
  },
  dataset_id: text,
  kind,
  provenance: shape(PROVENANCE),
  models: listOf(shape<ScoreModel>({ id: text, label: text })),
  rows: listOf(
    shape<ScoreRow>({
      key: text,
      test_case: text,
      opt: level,
      model: text,
      experiment_id: text,
      tier,
      experiment_tier: tier,
      stable_key: text,
      ground_truth: text,
      f1_top1: unit,
      f1_topk: unit,
      exact_top1: flag,
      exact_topk: flag,
      best_index: count,
      uplift: unit,
    }),
  ),
  unscorable: listOf(
    shape<UnscorablePrediction>({ key: text, model: text, experiment_id: text, reason: oneOf(UNSCORABLE_REASONS) }),
  ),
  missing_predictions: listOf(
    shape<MissingPrediction>({
      key: text,
      test_case: text,
      opt: level,
      dwarf_function_name: orNull(text),
      tier,
      dwarf_total_range_bytes: count,
      models_missing: listOf(text),
      has_no_prediction: flag,
    }),
  ),
  stats: shape(STATS),
};

const REQUIRED_COUNTS = [
  'stored_predictions',
  'scored',
  'unscorable',
  'tiered_functions_without_any_prediction',
  'tiered_function_model_pairs_without_prediction',
] as const;

/**
 * Check a parsed scores file against the schema and its own bookkeeping;
 * throws with the offending path. `where` names the file in the message.
 */
export function validateScoresFile(raw: unknown, where: string): ScoresFile {
  shape(FILE)(raw, where);
  const file = raw as ScoresFile;

  const models = new Set<string>();
  file.models.forEach((m, i) => {
    if (models.has(m.id)) throw new Error(`${where}.models[${i}].id: model ${JSON.stringify(m.id)} is listed twice`);
    models.add(m.id);
  });
  const knownModel = (rows: readonly { model: string }[], path: string): void => {
    rows.forEach((row, i) => {
      if (!models.has(row.model)) {
        throw new Error(`${path}[${i}].model: ${JSON.stringify(row.model)} is not one of the file's models`);
      }
    });
  };
  knownModel(file.rows, `${where}.rows`);
  knownModel(file.unscorable, `${where}.unscorable`);
  for (const [name, rows] of Object.entries(file.stats)) {
    if (name === 'by_program' || name === 'tier_relabel') continue;
    knownModel(rows as { model: string }[], `${where}.stats.${name}`);
  }

  const seen = new Set<string>();
  const once = (rows: readonly { key: string; model: string }[], path: string): void => {
    rows.forEach((row, i) => {
      const pair = `${row.key}\u0000${row.model}`;
      if (seen.has(pair)) {
        throw new Error(`${path}[${i}]: second entry for key ${JSON.stringify(row.key)} and model ${JSON.stringify(row.model)}`);
      }
      seen.add(pair);
    });
  };
  once(file.rows, `${where}.rows`);
  once(file.unscorable, `${where}.unscorable`);

  const counts = file.provenance.counts;
  for (const name of REQUIRED_COUNTS) {
    if (!(name in counts)) throw new Error(`${where}.provenance.counts.${name}: missing`);
  }
  const expected: [string, number][] = [
    ['scored', file.rows.length],
    ['unscorable', file.unscorable.length],
    ['stored_predictions', file.rows.length + file.unscorable.length],
  ];
  for (const [name, value] of expected) {
    if (counts[name] !== value) {
      throw new Error(`${where}.provenance.counts.${name}: is ${String(counts[name])}, but the file holds ${value}`);
    }
  }
  return file;
}

/** Check a parsed scores-index.json; throws with the offending path. */
export function validateScoresIndex(raw: unknown, where: string): ScoresIndex {
  shape<ScoresIndex>({
    schema_version: (v, w) => {
      if (v !== SCORES_SCHEMA_VERSION) {
        fail(w, `scores schema version ${SCORES_SCHEMA_VERSION} (run tools/rescore.py again)`, v);
      }
    },
    datasets: listOf(
      shape<ScoresIndexEntry>({
        id: text,
        kind,
        file: text,
        generated_at: text,
        bundle_generated_at: text,
        scorer_version: text,
        rows: count,
        unscorable: count,
      }),
    ),
  })(raw, where);
  const index = raw as ScoresIndex;
  const ids = new Set<string>();
  index.datasets.forEach((entry, i) => {
    if (ids.has(entry.id)) throw new Error(`${where}.datasets[${i}].id: dataset ${JSON.stringify(entry.id)} is listed twice`);
    ids.add(entry.id);
  });
  return index;
}
