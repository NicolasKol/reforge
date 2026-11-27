/**
 * Selectors over a scores file for the Metrics view and the Function view.
 *
 * Nothing here is a statistic: every mean, interval, p-value, count and ECDF
 * step is read from the file. These functions select, join, order and — for
 * drawing only — put identical points on one mark.
 */

import type { Bundle, JoinedRow, Level } from './bundle.ts';
import type {
  PairedCohort,
  PairedFunction,
  PairedResult,
  ProgramStats,
  ScoredTier,
  ScoreRow,
  ScoresFile,
  ScoresKind,
  ScoreSummary,
  UpliftResult,
} from './scores.ts';

export type TierFilter = 'all' | ScoredTier;
export const TIER_FILTERS: readonly TierFilter[] = ['all', 'GOLD', 'SILVER', 'BRONZE'];

// ── Models ──────────────────────────────────────────────────────────────────

export function modelLabels(scores: ScoresFile): Map<string, string> {
  return new Map(scores.models.map((m) => [m.id, m.label]));
}

/**
 * Model ids from the highest to the lowest all-tier mean top-1 F1. Every
 * panel lists the models in this one order, whatever filter is set, so a row
 * keeps its place.
 */
export function modelOrder(scores: ScoresFile): string[] {
  const mean = new Map(scores.stats.by_model.map((s) => [s.model, s.f1_mean]));
  const position = new Map(scores.models.map((m, i) => [m.id, i]));
  return scores.models
    .map((m) => m.id)
    .sort((a, b) => (mean.get(b) ?? -1) - (mean.get(a) ?? -1) || position.get(a)! - position.get(b)!);
}

// ── A · model × level ───────────────────────────────────────────────────────

export interface ModelLevelRow {
  model: string;
  label: string;
  /** The model's summary over all levels under the tier filter; null when it has no such prediction. */
  overall: ScoreSummary | null;
  /** One cell per level; null where the file has no cell (no prediction there). */
  levels: Record<Level, ScoreSummary | null>;
}

/** The model × level table under a tier filter, rows in `modelOrder`. */
export function modelLevelTable(scores: ScoresFile, tier: TierFilter): ModelLevelRow[] {
  const labels = modelLabels(scores);
  const { stats } = scores;
  return modelOrder(scores).map((model) => {
    const overall =
      tier === 'all'
        ? stats.by_model.find((s) => s.model === model)
        : stats.by_model_tier.find((s) => s.model === model && s.tier === tier);
    const cell = (opt: Level): ScoreSummary | null =>
      (tier === 'all'
        ? stats.by_model_level.find((s) => s.model === model && s.opt === opt)
        : stats.by_model_level_tier.find((s) => s.model === model && s.opt === opt && s.tier === tier)) ?? null;
    return {
      model,
      label: labels.get(model) ?? model,
      overall: overall ?? null,
      levels: { O0: cell('O0'), O1: cell('O1'), O2: cell('O2'), O3: cell('O3') },
    };
  });
}

/** The paired -O0 → -O3 result of every model for one cohort, in `modelOrder`; null where the file has none. */
export function pairedByModel(scores: ScoresFile, cohort: PairedCohort): (PairedResult | null)[] {
  return modelOrder(scores).map((model) => scores.stats.paired.find((p) => p.cohort === cohort && p.model === model) ?? null);
}

/**
 * Half-width of an axis around 0 that holds every paired mean and interval of
 * both cohorts, so switching the cohort does not rescale it: the largest
 * absolute value, rounded up to the next 0.05.
 */
export function pairedAxisExtent(scores: ScoresFile): number {
  let extent = 0;
  for (const p of scores.stats.paired) {
    for (const v of [p.mean_delta, p.ci_lo, p.ci_hi]) if (v !== null) extent = Math.max(extent, Math.abs(v));
  }
  return Math.max(0.05, Math.ceil(extent * 20 - 1e-9) / 20);
}

// ── B · per-function pairs ──────────────────────────────────────────────────

/** The pairs of one model in one cohort (`all_levels` is the flagged subset of the listed `o0_o3` pairs). */
export function cohortPairs(scores: ScoresFile, cohort: PairedCohort, model: string): PairedFunction[] {
  return scores.stats.pairs.filter((p) => p.model === model && (cohort === 'o0_o3' || p.at_all_levels));
}

export interface PairCell {
  /** F1 at -O0 and at -O3 shared by the functions of this mark. */
  f1_o0: number;
  f1_o3: number;
  count: number;
  stableKeys: string[];
}

const CELL_DECIMALS = 9;

/**
 * One mark per distinct (F1 at -O0, F1 at -O3): the values are few and
 * discrete, so most functions share a point. Values equal to nine decimals
 * are the same point. Ordered by F1 at -O0, then at -O3.
 */
export function pairCells(pairs: readonly PairedFunction[]): PairCell[] {
  const cells = new Map<string, PairCell>();
  for (const p of pairs) {
    const id = `${p.f1_o0.toFixed(CELL_DECIMALS)}|${p.f1_o3.toFixed(CELL_DECIMALS)}`;
    const cell = cells.get(id);
    if (cell) {
      cell.count += 1;
      cell.stableKeys.push(p.stable_key);
    } else {
      cells.set(id, { f1_o0: p.f1_o0, f1_o3: p.f1_o3, count: 1, stableKeys: [p.stable_key] });
    }
  }
  return [...cells.values()].sort((a, b) => a.f1_o0 - b.f1_o0 || a.f1_o3 - b.f1_o3);
}

export type PairKind = 'fail' | 'same' | 'worse' | 'better';

/**
 * Where a mark lies, with the file's own tolerance and the definitions of its
 * paired counts: worse (F1 at -O0 above F1 at -O3), better, the same, or 0 at
 * both levels. Only the mark's style depends on it; the counts shown are the file's.
 */
export function pairKind(cell: Pick<PairCell, 'f1_o0' | 'f1_o3'>, tolerance: number): PairKind {
  const delta = cell.f1_o0 - cell.f1_o3;
  if (delta > tolerance) return 'worse';
  if (delta < -tolerance) return 'better';
  return Math.max(cell.f1_o0, cell.f1_o3) <= tolerance ? 'fail' : 'same';
}

export interface PairedFunctionRef {
  /** The key of the scores file's paired analysis. */
  stableKey: string;
  /** The bundle row the model's -O0 prediction was made for; null when the pair cannot be resolved. */
  row: JoinedRow | null;
}

/**
 * Resolve the functions of a mark to bundle rows: a pair's (model, stable
 * key) names the model's score rows at -O0, and a score row's `key` is a
 * bundle row's. The scores' stable key is never compared with the bundle's.
 * A header function has several rows at -O0; the first in file order stands
 * for it (they are entries of one function).
 */
export function pairResolver(scores: ScoresFile, bundle: Bundle): (model: string, stableKey: string) => PairedFunctionRef {
  const rowByKey = new Map(bundle.functions.map((f) => [f.key, f]));
  const keyAtO0 = new Map<string, string>();
  for (const r of scores.rows) {
    if (r.opt !== 'O0') continue;
    const id = `${r.model}\u0000${r.stable_key}`;
    if (!keyAtO0.has(id)) keyAtO0.set(id, r.key);
  }
  return (model, stableKey) => {
    const key = keyAtO0.get(`${model}\u0000${stableKey}`);
    return { stableKey, row: key === undefined ? null : (rowByKey.get(key) ?? null) };
  };
}

// ── C · top-k uplift ────────────────────────────────────────────────────────

export interface UpliftSeries {
  model: string;
  label: string;
  result: UpliftResult | null;
  /** The file's ECDF steps, as given: `shares[i]` of the predictions have an uplift ≤ `xs[i]`. */
  xs: number[];
  shares: number[];
}

/** The uplift table and ECDF steps per model, in `modelOrder`. The steps are the file's, untouched. */
export function upliftSeries(scores: ScoresFile): UpliftSeries[] {
  const labels = modelLabels(scores);
  return modelOrder(scores).map((model) => {
    const points = scores.stats.uplift_ecdf.filter((p) => p.model === model);
    return {
      model,
      label: labels.get(model) ?? model,
      result: scores.stats.uplift.find((u) => u.model === model) ?? null,
      xs: points.map((p) => p.uplift),
      shares: points.map((p) => p.cum_share),
    };
  });
}

// ── D · per program ─────────────────────────────────────────────────────────

export interface ProgramRow extends ProgramStats {
  test_case: string;
}

/** Per-program rows, all models pooled (`model` null) or one model's, from the highest mean top-1 F1 down. */
export function programTable(scores: ScoresFile, model: string | null): ProgramRow[] {
  const rows: ProgramRow[] =
    model === null ? scores.stats.by_program : scores.stats.by_program_model.filter((p) => p.model === model);
  return [...rows].sort((a, b) => b.f1_mean - a.f1_mean || a.test_case.localeCompare(b.test_case));
}

// ── Function view ───────────────────────────────────────────────────────────

/** Score rows by bundle row key and model. */
export function scoreIndex(scores: ScoresFile): (key: string, model: string) => ScoreRow | undefined {
  const index = new Map(scores.rows.map((r) => [`${r.key}\u0000${r.model}`, r]));
  return (key, model) => index.get(`${key}\u0000${model}`);
}

// ── What the scores are ─────────────────────────────────────────────────────

export function kindLabel(kind: ScoresKind): string {
  return kind === 'rescored' ? 'rescored' : 'stored score, as published';
}

export interface ScoresFacts {
  kind: ScoresKind;
  /** One sentence, in plain words, on what these scores are. */
  what: string;
  /** Counts from the file's provenance, as sentences. Kind-specific. */
  lines: string[];
  /** (function, model) pairs without a prediction, from the file's counts. */
  missing: string;
  /** Scorer, seed, resamples, generation time. */
  method: string;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;

/**
 * The block at the top of the Metrics view. Every number is one of the
 * file's `provenance.counts`; a count the file does not carry is said to be
 * missing instead of being derived here.
 */
export function scoresFacts(scores: ScoresFile): ScoresFacts {
  const { counts, method } = scores.provenance;
  const n = (name: string): string => {
    const value = counts[name];
    return value === undefined ? `(no count "${name}" in the file)` : value.toLocaleString('en-US');
  };
  const scored = `${n('scored')} of ${n('stored_predictions')} stored predictions are scored, by ${n('models')} models on ${n('functions_with_scores')} functions; ${n('unscorable')} could not be scored.`;

  const lines =
    scores.kind === 'stored-as-published'
      ? [
          scored,
          `Known defects, counted and not corrected: ${n('stored_rows_scored_against_empty_ground_truth')} predictions on ${n('functions_scored_against_empty_ground_truth')} functions were scored against an empty name (their F1 is 0 by construction), and ${n('stored_rows_scored_against_another_name')} predictions on ${n('functions_scored_against_another_name')} functions against another function's name.`,
          `The tier is the tier of the experiment a prediction was collected in; the stored stable key is that of another function on ${n('stored_rows_with_stable_key_of_another_function')} rows.`,
        ]
      : [
          scored,
          `No model was called. ${n('scored_with_another_ground_truth_than_stored')} predictions have another ground-truth name than the one they were stored with, ${n('scored_with_another_top1_f1_than_stored')} another top-1 F1, and ${n('scored_in_another_tier_than_their_experiment')} sit in another tier than the experiment that collected them.`,
        ];

  const pairs = counts.tiered_function_model_pairs_without_prediction;
  const none = counts.tiered_functions_without_any_prediction;
  const missing =
    pairs === undefined || none === undefined
      ? 'The file does not say how many (function, model) pairs lack a prediction.'
      : `${plural(pairs, '(function, model) pair')} ${pairs === 1 ? 'has' : 'have'} no prediction, out of ${n('tiered_functions')} tiered functions × ${n('models')} models; ` +
        `${plural(none, 'tiered function')} ${none === 1 ? 'has' : 'have'} none from any model.`;

  return {
    kind: scores.kind,
    what:
      scores.kind === 'stored-as-published'
        ? 'Stored scores, exactly as the pipeline wrote them and as the thesis reports them. Nothing is corrected.'
        : 'The stored predictions, scored again with the pipeline scorer against the names and tiers of this dataset.',
    lines,
    missing,
    method:
      `scorer ${scores.provenance.scorer_version} · rescore ${scores.provenance.rescore_version} · ` +
      `${Math.round(method.bootstrap_interval * 100)} % bootstrap intervals, ${method.bootstrap_resamples.toLocaleString('en-US')} resamples, seed ${method.bootstrap_seed} · ` +
      `generated ${scores.provenance.generated_at}`,
  };
}

// ── Formatting (no arithmetic beyond rounding for display) ──────────────────

export function formatF1(value: number | null | undefined): string {
  return value === null || value === undefined ? '–' : value.toFixed(3);
}

export function formatShare(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined ? '–' : `${(value * 100).toFixed(digits)} %`;
}

export function formatSigned(value: number | null | undefined, digits = 4): string {
  if (value === null || value === undefined) return '–';
  const text = Math.abs(value).toFixed(digits);
  if (Number(text) === 0) return text;
  return `${value > 0 ? '+' : '−'}${text}`;
}

/** A p-value: three decimals, or an exponent below 0.001. */
export function formatP(value: number | null | undefined): string {
  if (value === null || value === undefined) return '–';
  if (value >= 0.001) return value.toFixed(3);
  if (value === 0) return '0';
  const [mantissa, exponent] = value.toExponential(1).split('e');
  return `${mantissa}e${Number(exponent)}`;
}

export function formatInterval(lo: number | null, hi: number | null, format: (v: number) => string): string {
  return lo === null || hi === null ? 'no interval' : `[${format(lo)}, ${format(hi)}]`;
}
