/**
 * The scores files tools/rescore.py wrote: the schema, the bookkeeping, the
 * statistics tied back to the rows they were computed from, and the reference
 * numbers — the thesis notebook's stored cell outputs for `published`, the
 * review's preview (journal_work/review/out_07_after_fix_preview.txt) for
 * `fix-replay`. A mismatch is a finding; nothing here is special-cased.
 */
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { LEVELS } from '../src/core/bundle.ts';
import { PAIRED_COHORTS, SCORED_TIERS, validateScoresFile, validateScoresIndex } from '../src/core/scores.ts';
import type { PairedCohort, ScoreRow, ScoresFile, ScoresIndex, ScoreSummary } from '../src/core/scores.ts';
import { DATA_DIR, loadBundle, loadIndex } from './helpers.ts';

const HOW_TO_RESCORE = 'Run `npm run rescore` (tools/rescore.py) after `npm run export`.';
const STORED_PREDICTIONS = 4837;

function loadScoresIndex(): ScoresIndex {
  const file = path.join(DATA_DIR, 'scores-index.json');
  if (!existsSync(file)) throw new Error(`${file} does not exist. ${HOW_TO_RESCORE}`);
  return validateScoresIndex(JSON.parse(readFileSync(file, 'utf8')), 'scores-index.json');
}

const cache = new Map<string, ScoresFile>();

/** A dataset's scores file, validated once. Throws (does not skip) when it is missing. */
function loadScores(id: string): ScoresFile {
  const cached = cache.get(id);
  if (cached) return cached;
  const entry = loadScoresIndex().datasets.find((d) => d.id === id);
  if (!entry) throw new Error(`Dataset "${id}" has no entry in public/data/scores-index.json. ${HOW_TO_RESCORE}`);
  const scores = validateScoresFile(JSON.parse(readFileSync(path.join(DATA_DIR, entry.file), 'utf8')), entry.file);
  cache.set(id, scores);
  return scores;
}

const mean = (xs: readonly number[]): number => xs.reduce((a, b) => a + b, 0) / xs.length;
const share = (xs: readonly boolean[]): number => xs.filter(Boolean).length / xs.length;
function median(xs: readonly number[]): number {
  const s = [...xs].sort((a, b) => a - b);
  const mid = s.length >> 1;
  return s.length % 2 === 1 ? s[mid]! : (s[mid - 1]! + s[mid]!) / 2;
}

/** |a − b| within the rounding of a number printed with `decimals` places. */
function expectPrinted(actual: number | null, printed: number, decimals: number, what: string): void {
  expect(actual, what).not.toBeNull();
  expect(Math.abs(actual! - printed), `${what}: ${String(actual)} vs printed ${printed}`).toBeLessThanOrEqual(
    0.5 * 10 ** -decimals * 1.0001,
  );
}

function modelId(scores: ScoresFile, label: string): string {
  const model = scores.models.find((m) => m.label === label);
  if (!model) throw new Error(`no model labelled ${label}`);
  return model.id;
}

function summaryOf(rows: readonly ScoreRow[]): Pick<
  ScoreSummary,
  'n' | 'f1_mean' | 'f1_median' | 'f1_nonzero_share' | 'exact_rate' | 'topk_f1_mean' | 'topk_f1_median' | 'topk_exact_rate'
> {
  return {
    n: rows.length,
    f1_mean: mean(rows.map((r) => r.f1_top1)),
    f1_median: median(rows.map((r) => r.f1_top1)),
    f1_nonzero_share: share(rows.map((r) => r.f1_top1 > 0)),
    exact_rate: share(rows.map((r) => r.exact_top1)),
    topk_f1_mean: mean(rows.map((r) => r.f1_topk)),
    topk_f1_median: median(rows.map((r) => r.f1_topk)),
    topk_exact_rate: share(rows.map((r) => r.exact_topk)),
  };
}

function expectSummary(actual: ScoreSummary, rows: readonly ScoreRow[], what: string): void {
  const expected = summaryOf(rows);
  expect(actual.n, `${what}.n`).toBe(expected.n);
  for (const field of Object.keys(expected) as (keyof typeof expected)[]) {
    expect(actual[field], `${what}.${field}`).toBeCloseTo(expected[field], 10);
  }
  // An interval of the mean contains the mean it belongs to.
  if (actual.f1_ci_lo !== null && actual.f1_ci_hi !== null) {
    expect(actual.f1_ci_lo, `${what}.f1_ci_lo`).toBeLessThanOrEqual(actual.f1_mean);
    expect(actual.f1_ci_hi, `${what}.f1_ci_hi`).toBeGreaterThanOrEqual(actual.f1_mean);
  } else {
    expect(rows.length, `${what}: no interval`).toBeLessThan(2);
  }
}

function groupBy<T>(items: readonly T[], keyOf: (item: T) => string): Map<string, T[]> {
  const groups = new Map<string, T[]>();
  for (const item of items) {
    const key = keyOf(item);
    const group = groups.get(key);
    if (group) group.push(item);
    else groups.set(key, [item]);
  }
  return groups;
}

/** The paired cohort of one model, rebuilt from its rows the way the notebook defines it. */
function pairsFromRows(rows: readonly ScoreRow[], model: string): Map<string, { o0: number; o3: number; all: boolean }> {
  const perKey = new Map<string, Map<string, number[]>>();
  for (const r of rows) {
    if (r.model !== model || r.stable_key === '' || r.stable_key.startsWith('_unstable')) continue;
    let levels = perKey.get(r.stable_key);
    if (!levels) perKey.set(r.stable_key, (levels = new Map()));
    const values = levels.get(r.opt);
    if (values) values.push(r.f1_top1);
    else levels.set(r.opt, [r.f1_top1]);
  }
  const out = new Map<string, { o0: number; o3: number; all: boolean }>();
  for (const [key, levels] of perKey) {
    const o0 = levels.get('O0');
    const o3 = levels.get('O3');
    if (!o0 || !o3) continue;
    out.set(key, { o0: mean(o0), o3: mean(o3), all: LEVELS.every((l) => levels.has(l)) });
  }
  return out;
}

const EXPECTED_KIND: Record<string, string> = { published: 'stored-as-published', 'fix-replay': 'rescored' };

describe('scores index', () => {
  it('validates and lists a scores file for every exported dataset', () => {
    const scoresIndex = loadScoresIndex();
    const ids = loadIndex().datasets.map((d) => d.id);
    expect(scoresIndex.datasets.map((d) => d.id), HOW_TO_RESCORE).toEqual(ids);
    expect(Object.keys(EXPECTED_KIND).sort()).toEqual([...ids].sort());
  });

  it('agrees with the files it lists', () => {
    for (const entry of loadScoresIndex().datasets) {
      const scores = loadScores(entry.id);
      expect(entry.file).toBe(`${entry.id}.scores.json`);
      expect(scores.dataset_id).toBe(entry.id);
      expect(entry.kind).toBe(scores.kind);
      expect(entry.kind).toBe(EXPECTED_KIND[entry.id]);
      expect(entry.generated_at).toBe(scores.provenance.generated_at);
      expect(entry.bundle_generated_at).toBe(scores.provenance.bundle.generated_at);
      expect(entry.scorer_version).toBe(scores.provenance.scorer_version);
      expect(entry.rows).toBe(scores.rows.length);
      expect(entry.unscorable).toBe(scores.unscorable.length);
    }
  });
});

for (const id of Object.keys(EXPECTED_KIND)) {
  describe(`scores file — ${id}`, () => {
    it('validates against the schema and was made from the bundle on disk', () => {
      const scores = loadScores(id);
      const bundle = loadBundle(id);
      // A re-export makes the scores stale: they must be written again.
      expect(scores.provenance.bundle.generated_at, HOW_TO_RESCORE).toBe(bundle.provenance.generated_at);
      expect(scores.provenance.bundle.exporter_version).toBe(bundle.provenance.exporter_version);
      expect(scores.provenance.scorer_version).toBe('2.0.0');
      expect(scores.provenance.method.bootstrap_resamples).toBe(10000);
      expect(scores.provenance.method.bootstrap_seed).toBe(42);
      expect(scores.provenance.pipeline_repo.scorer_modified).toBe(false);
    });

    it('was written only after the scorer reproduced every stored score and the bundle matched the stored files', () => {
      const checks = new Map(loadScores(id).provenance.checks.map((c) => [c.name, c]));
      for (const check of checks.values()) expect(check.passed, check.name).toBe(check.of);
      expect(checks.get('scorer_fidelity_token_f1')).toMatchObject({ passed: STORED_PREDICTIONS, of: STORED_PREDICTIONS });
      // Best-of-3 on the rows that have several candidates; two answers did not parse.
      expect(checks.get('scorer_fidelity_token_f1_topk')).toMatchObject({ passed: 4835, of: 4835 });
      expect(checks.get('bundle_pairs_are_stored_pairs')).toMatchObject({ passed: STORED_PREDICTIONS, of: STORED_PREDICTIONS });
      expect(checks.get('bundle_names_are_stored_candidates')).toMatchObject({ passed: STORED_PREDICTIONS, of: STORED_PREDICTIONS });
    });

    it('accounts for every stored prediction, on rows that exist in the bundle', () => {
      const scores = loadScores(id);
      const bundle = loadBundle(id);
      const counts = scores.provenance.counts;
      expect(scores.rows.length + scores.unscorable.length).toBe(STORED_PREDICTIONS);
      expect(counts.stored_predictions).toBe(STORED_PREDICTIONS);
      expect(counts.scored! + counts.unscorable!).toBe(STORED_PREDICTIONS);
      expect(scores.provenance.stored_scores).toMatchObject({ experiments: 77, rows: STORED_PREDICTIONS });

      const functionKeys = new Set(bundle.functions.map((f) => f.key));
      expect(scores.rows.filter((r) => !functionKeys.has(r.key))).toEqual([]);

      const inBundle = new Set<string>();
      for (const [key, byModel] of Object.entries(bundle.predictions.by_key)) {
        for (const model of Object.keys(byModel)) inBundle.add(`${key}|${model}`);
      }
      const inScores = [...scores.rows, ...scores.unscorable].map((r) => `${r.key}|${r.model}`);
      expect(new Set(inScores).size).toBe(inScores.length);
      expect(inScores.filter((p) => !inBundle.has(p))).toEqual([]);
      expect(inScores).toHaveLength(inBundle.size);
      expect(scores.models.map((m) => m.id).sort()).toEqual([...bundle.predictions.models].sort());
    });

    it('has rows whose fields agree with each other and with the bundle', () => {
      const scores = loadScores(id);
      const bundle = loadBundle(id);
      const wrong: unknown[] = [];
      for (const r of scores.rows) {
        const prediction = bundle.predictions.by_key[r.key]![r.model]!;
        const [testCase, opt] = r.key.split('|');
        const ok =
          r.test_case === testCase &&
          r.opt === opt &&
          r.experiment_id === prediction.experiment_id &&
          r.f1_top1 <= r.f1_topk &&
          // Same doubles, same subtraction: exact.
          r.uplift === r.f1_topk - r.f1_top1 &&
          (r.best_index === 0) === (r.uplift === 0) &&
          r.best_index < prediction.names.length &&
          (!r.exact_top1 || r.exact_topk);
        if (!ok) wrong.push(r);
      }
      expect(wrong.slice(0, 5)).toEqual([]);
    });

    it('reports per-model, per-tier, per-level and per-program statistics that are those of its rows', () => {
      const scores = loadScores(id);
      const { stats, rows } = scores;
      const cells: [string, readonly (ScoreSummary & Partial<Pick<ScoreRow, 'model' | 'opt' | 'tier'>>)[], (r: ScoreRow) => string][] = [
        ['by_model', stats.by_model, (r) => r.model],
        ['by_model_tier', stats.by_model_tier, (r) => `${r.model}|${r.tier}`],
        ['by_model_level', stats.by_model_level, (r) => `${r.model}|${r.opt}`],
        ['by_model_level_tier', stats.by_model_level_tier, (r) => `${r.model}|${r.opt}|${r.tier}`],
      ];
      for (const [name, list, keyOf] of cells) {
        const groups = groupBy(rows, keyOf);
        const keyOfCell = (c: (typeof list)[number]): string =>
          keyOf({ model: c.model, opt: c.opt, tier: c.tier } as ScoreRow);
        // Every non-empty cell is reported once, and no empty one.
        expect(list.map(keyOfCell).sort(), name).toEqual([...groups.keys()].sort());
        for (const cell of list) expectSummary(cell, groups.get(keyOfCell(cell))!, `${name}[${keyOfCell(cell)}]`);
      }
      expect(stats.by_model.map((s) => s.model)).toEqual(scores.models.map((m) => m.id));

      const programs = groupBy(rows, (r) => r.test_case);
      expect(stats.by_program.map((p) => p.test_case)).toEqual([...programs.keys()].sort());
      expect(stats.by_program).toHaveLength(15);
      for (const p of stats.by_program) {
        const own = programs.get(p.test_case)!;
        expect(p.n).toBe(own.length);
        expect(p.n_stable_keys).toBe(new Set(own.map((r) => r.stable_key)).size);
        expect(p.f1_mean).toBeCloseTo(mean(own.map((r) => r.f1_top1)), 10);
        expect(p.f1_median).toBeCloseTo(median(own.map((r) => r.f1_top1)), 10);
        expect(p.f1_zero_share).toBeCloseTo(share(own.map((r) => r.f1_top1 === 0)), 10);
        expect(p.exact_rate).toBeCloseTo(share(own.map((r) => r.exact_top1)), 10);
        expect(p.topk_f1_mean).toBeCloseTo(mean(own.map((r) => r.f1_topk)), 10);
        expect(p.mean_uplift).toBeCloseTo(mean(own.map((r) => r.uplift)), 10);
      }
      const programModels = groupBy(rows, (r) => `${r.test_case}|${r.model}`);
      expect(stats.by_program_model.map((p) => `${p.test_case}|${p.model}`).sort()).toEqual([...programModels.keys()].sort());
      for (const p of stats.by_program_model) {
        const own = programModels.get(`${p.test_case}|${p.model}`)!;
        expect(p.n).toBe(own.length);
        expect(p.f1_mean).toBeCloseTo(mean(own.map((r) => r.f1_top1)), 10);
        expect(p.topk_f1_mean).toBeCloseTo(mean(own.map((r) => r.f1_topk)), 10);
      }

      const relabel = groupBy(rows, (r) => `${r.experiment_tier}|${r.tier}`);
      expect(stats.tier_relabel.map((t) => `${t.experiment_tier}|${t.tier}`).sort()).toEqual([...relabel.keys()].sort());
      for (const t of stats.tier_relabel) expect(t.n).toBe(relabel.get(`${t.experiment_tier}|${t.tier}`)!.length);
    });

    it('builds the paired cohorts and their counts from the rows', () => {
      const scores = loadScores(id);
      const eps = scores.provenance.method.zero_tolerance;
      expect(eps).toBe(1e-12);
      for (const { id: model } of scores.models) {
        const rebuilt = pairsFromRows(scores.rows, model);
        const listed = scores.stats.pairs.filter((p) => p.model === model);
        expect(listed.map((p) => p.stable_key).sort()).toEqual([...rebuilt.keys()].sort());
        for (const p of listed) {
          const own = rebuilt.get(p.stable_key)!;
          expect(p.f1_o0).toBeCloseTo(own.o0, 12);
          expect(p.f1_o3).toBeCloseTo(own.o3, 12);
          expect(p.at_all_levels).toBe(own.all);
        }
        for (const cohort of PAIRED_COHORTS) {
          const result = scores.stats.paired.find((p) => p.cohort === cohort && p.model === model)!;
          expect(result, `${cohort} ${model}`).toBeDefined();
          const members = listed.filter((p) => cohort === 'o0_o3' || p.at_all_levels);
          const deltas = members.map((p) => p.f1_o0 - p.f1_o3);
          expect(result.n_pairs).toBe(members.length);
          expect(result.mean_delta).toBeCloseTo(mean(deltas), 10);
          expect(result.median_delta).toBeCloseTo(median(deltas), 10);
          expect(result.n_degraded).toBe(deltas.filter((d) => d > eps).length);
          expect(result.n_improved).toBe(deltas.filter((d) => d < -eps).length);
          expect(result.n_unchanged).toBe(deltas.filter((d) => Math.abs(d) <= eps).length);
          expect(result.n_degraded + result.n_improved + result.n_unchanged).toBe(result.n_pairs);
          expect(result.n_always_fail).toBe(members.filter((p) => Math.max(p.f1_o0, p.f1_o3) <= eps).length);
          expect(result.n_always_fail).toBeLessThanOrEqual(result.n_unchanged);
          expect(result.ci_lo!).toBeLessThanOrEqual(result.mean_delta);
          expect(result.ci_hi!).toBeGreaterThanOrEqual(result.mean_delta);
          expect(result.p_holm!).toBeGreaterThanOrEqual(result.p_wilcoxon!);
        }
      }
      expect(scores.stats.paired).toHaveLength(PAIRED_COHORTS.length * scores.models.length);
    });

    it('holds Holm-adjusted p-values that follow from the raw ones', () => {
      const scores = loadScores(id);
      const holm = (ps: number[]): number[] => {
        const order = ps.map((p, i) => [p, i] as const).sort((a, b) => a[0] - b[0]);
        const out = new Array<number>(ps.length);
        let running = 0;
        order.forEach(([p, i], rank) => {
          running = Math.max(running, (ps.length - rank) * p);
          out[i] = Math.min(1, running);
        });
        return out;
      };
      const families = [
        ...PAIRED_COHORTS.map((cohort: PairedCohort) => scores.stats.paired.filter((p) => p.cohort === cohort)),
        scores.stats.uplift,
      ];
      for (const family of families) {
        const adjusted = holm(family.map((r) => r.p_wilcoxon!));
        family.forEach((r, i) => expect(r.p_holm! / adjusted[i]!).toBeCloseTo(1, 9));
      }
    });

    it('reports the top-k uplift and its ECDF from the rows', () => {
      const scores = loadScores(id);
      for (const { id: model } of scores.models) {
        const own = scores.rows.filter((r) => r.model === model);
        const u = scores.stats.uplift.find((x) => x.model === model)!;
        expect(u.n).toBe(own.length);
        expect(u.n_improved).toBe(own.filter((r) => r.uplift > 0).length);
        expect(u.improved_share).toBeCloseTo(u.n_improved / u.n, 12);
        expect(u.mean_uplift).toBeCloseTo(mean(own.map((r) => r.uplift)), 10);
        expect(u.best_index_counts.reduce((a, b) => a + b, 0)).toBe(u.n);
        u.best_index_counts.forEach((n, i) => expect(n).toBe(own.filter((r) => r.best_index === i).length));
        expect(u.best_index_counts[0]).toBe(u.n - u.n_improved);

        const points = scores.stats.uplift_ecdf.filter((p) => p.model === model);
        const distinct = [...new Set(own.map((r) => r.uplift))].sort((a, b) => a - b);
        expect(points.map((p) => p.uplift)).toEqual(distinct);
        expect(points[0]!.uplift).toBe(0);
        points.forEach((p) =>
          expect(p.cum_share).toBeCloseTo(own.filter((r) => r.uplift <= p.uplift).length / own.length, 12),
        );
        expect(points.at(-1)!.cum_share).toBe(1);
      }
    });

    it('lists every tiered function that lacks a prediction from some model', () => {
      const scores = loadScores(id);
      const bundle = loadBundle(id);
      const expected = bundle.functions
        .filter((f) => (SCORED_TIERS as readonly string[]).includes(f.confidence_tier))
        .map((f) => ({
          key: f.key,
          models_missing: bundle.predictions.models.filter((m) => !(bundle.predictions.by_key[f.key] ?? {})[m]),
        }))
        .filter((f) => f.models_missing.length > 0);
      expect(scores.missing_predictions.map((m) => ({ key: m.key, models_missing: m.models_missing }))).toEqual(expected);
      const counts = scores.provenance.counts;
      expect(counts.tiered_function_model_pairs_without_prediction).toBe(
        expected.reduce((n, f) => n + f.models_missing.length, 0),
      );
      expect(counts.tiered_functions_without_any_prediction).toBe(
        scores.missing_predictions.filter((m) => m.has_no_prediction).length,
      );
      for (const m of scores.missing_predictions) {
        expect(m.has_no_prediction).toBe(m.models_missing.length === bundle.predictions.models.length);
      }
    });
  });
}

// ── published: the thesis notebook's stored cell outputs ────────────────────

/** RESULTS_thesis_figures.ipynb cell 7 (all tiers) and TEST_thesis_analysis.ipynb cell 12 (top-k columns). */
const NOTEBOOK_RANKING: Record<string, { n: number; mean: number; ci: string; median: number; nonzeroPct: number; emPct: number; topkMean: number; topkCi: string }> = {
  'Claude Sonnet 4.5': { n: 692, mean: 0.291598, ci: '[0.267, 0.317]', median: 0, nonzeroPct: 49.710983, emPct: 7.080925, topkMean: 0.407129, topkCi: '[0.381, 0.434]' },
  'GPT-5.1': { n: 692, mean: 0.265782, ci: '[0.245, 0.287]', median: 0.285714, nonzeroPct: 54.190751, emPct: 2.745665, topkMean: 0.345383, topkCi: '[0.324, 0.367]' },
  'DeepSeek R1': { n: 685, mean: 0.263916, ci: '[0.240, 0.288]', median: 0, nonzeroPct: 48.321168, emPct: 5.985401, topkMean: 0.357829, topkCi: '[0.332, 0.383]' },
  'Qwen3 Coder': { n: 692, mean: 0.246229, ci: '[0.223, 0.270]', median: 0, nonzeroPct: 44.219653, emPct: 4.479769, topkMean: 0.308767, topkCi: '[0.285, 0.333]' },
  'DeepSeek V3': { n: 692, mean: 0.226989, ci: '[0.206, 0.248]', median: 0, nonzeroPct: 44.942197, emPct: 1.878613, topkMean: 0.300991, topkCi: '[0.277, 0.325]' },
  'Llama-3.1 70B': { n: 692, mean: 0.22178, ci: '[0.200, 0.244]', median: 0, nonzeroPct: 41.907514, emPct: 3.034682, topkMean: 0.297137, topkCi: '[0.275, 0.320]' },
  'GPT-4o mini': { n: 692, mean: 0.177312, ci: '[0.158, 0.197]', median: 0, nonzeroPct: 35.83815, emPct: 3.034682, topkMean: 0.233505, topkCi: '[0.212, 0.256]' },
};

/** RESULTS_thesis_figures.ipynb cell 7, GOLD-tier table. */
const NOTEBOOK_GOLD: Record<string, { n: number; mean: number; ci: string; median: number; nonzeroPct: number; emPct: number }> = {
  'Claude Sonnet 4.5': { n: 494, mean: 0.297484, ci: '[0.267, 0.328]', median: 0, nonzeroPct: 48.380567, emPct: 8.299595 },
  'GPT-5.1': { n: 494, mean: 0.272518, ci: '[0.248, 0.299]', median: 0.285714, nonzeroPct: 54.8583, emPct: 1.619433 },
  'DeepSeek R1': { n: 487, mean: 0.261453, ci: '[0.233, 0.291]', median: 0, nonzeroPct: 46.817248, emPct: 6.365503 },
  'Qwen3 Coder': { n: 494, mean: 0.241758, ci: '[0.214, 0.271]', median: 0, nonzeroPct: 41.295547, emPct: 5.263158 },
  'Llama-3.1 70B': { n: 494, mean: 0.219163, ci: '[0.193, 0.245]', median: 0, nonzeroPct: 39.676113, emPct: 3.441296 },
  'DeepSeek V3': { n: 494, mean: 0.215857, ci: '[0.191, 0.241]', median: 0, nonzeroPct: 41.700405, emPct: 1.619433 },
  'GPT-4o mini': { n: 494, mean: 0.176383, ci: '[0.152, 0.202]', median: 0, nonzeroPct: 32.995951, emPct: 3.643725 },
};

/**
 * Figure 3, panel A. Printed in the figure for Claude Sonnet 4.5 and GPT-4o
 * mini at all four levels; -O0 and -O3 of the others from the review's
 * reproduction of the same cells (out_06_scoring_stats.txt §5).
 */
const FIGURE3_MEANS: Record<string, Partial<Record<string, number>>> = {
  'Claude Sonnet 4.5': { O0: 0.296, O1: 0.311, O2: 0.278, O3: 0.278 },
  'GPT-4o mini': { O0: 0.207, O1: 0.19, O2: 0.149, O3: 0.149 },
  'DeepSeek V3': { O0: 0.26, O3: 0.192 },
  'DeepSeek R1': { O0: 0.288, O3: 0.24 },
  'GPT-5.1': { O0: 0.278, O3: 0.268 },
  'Llama-3.1 70B': { O0: 0.243, O3: 0.195 },
  'Qwen3 Coder': { O0: 0.26, O3: 0.227 },
};

/** TEST_thesis_analysis.ipynb cell 8: predictions per (model, tier, level); DeepSeek R1 lacks seven. */
const GRID: Record<string, Record<string, number[]>> = {
  default: { GOLD: [196, 121, 92, 85], SILVER: [29, 23, 32, 34], BRONZE: [0, 17, 30, 33] },
  'DeepSeek R1': { GOLD: [196, 119, 88, 84], SILVER: [29, 23, 32, 34], BRONZE: [0, 17, 30, 33] },
};

/**
 * Paired O0 → O3. n, mean delta, p, r and Holm p: RESULTS cell 10; interval and
 * degraded: RESULTS cell 17; improved and always-fail: TEST_thesis_analysis cell 19.
 */
const NOTEBOOK_PAIRED: Record<string, { n: number; delta: number; p: number; r: number; holm: number; ci: string; degraded: number; improved: number; alwaysFail: number }> = {
  'Claude Sonnet 4.5': { n: 127, delta: -0.002137, p: 0.503416, r: -0.001681, holm: 1, ci: '[-0.043, 0.040]', degraded: 17, improved: 17, alwaysFail: 48 },
  'GPT-5.1': { n: 125, delta: -0.006495, p: 0.520587, r: -0.008296, holm: 1, ci: '[-0.052, 0.037]', degraded: 29, improved: 22, alwaysFail: 34 },
  'DeepSeek R1': { n: 122, delta: 0.024688, p: 0.141359, r: 0.185859, holm: 0.565436, ci: '[-0.022, 0.074]', degraded: 25, improved: 19, alwaysFail: 47 },
  'Qwen3 Coder': { n: 126, delta: -0.001965, p: 0.451967, r: 0.026455, holm: 1, ci: '[-0.048, 0.043]', degraded: 14, improved: 13, alwaysFail: 55 },
  'DeepSeek V3': { n: 126, delta: 0.031217, p: 0.029933, r: 0.349528, holm: 0.209529, ci: '[-0.002, 0.065]', degraded: 25, improved: 13, alwaysFail: 57 },
  'Llama-3.1 70B': { n: 125, delta: 0.0328, p: 0.053079, r: 0.361823, holm: 0.265395, ci: '[-0.005, 0.074]', degraded: 17, improved: 9, alwaysFail: 60 },
  'GPT-4o mini': { n: 127, delta: 0.027709, p: 0.038711, r: 0.403077, holm: 0.232267, ci: '[-0.002, 0.060]', degraded: 16, improved: 9, alwaysFail: 71 },
};

/** RESULTS cell 14 (Figure 5); raw Wilcoxon p from TEST_thesis_analysis cell 14. */
const NOTEBOOK_UPLIFT: Record<string, { n: number; improved: number; mean: number; ci: string; d: number; p: number; holm: number }> = {
  'Claude Sonnet 4.5': { n: 692, improved: 175, mean: 0.115531, ci: '[0.0981, 0.1339]', d: 0.484251, p: 6.748188e-31, holm: 3.374094e-30 },
  'DeepSeek R1': { n: 685, improved: 183, mean: 0.093913, ci: '[0.0798, 0.1088]', d: 0.486705, p: 3.192881e-32, holm: 2.235016e-31 },
  'GPT-5.1': { n: 692, improved: 182, mean: 0.0796, ci: '[0.0673, 0.0921]', d: 0.476924, p: 5.259755e-32, holm: 3.155853e-31 },
  'Llama-3.1 70B': { n: 692, improved: 115, mean: 0.075358, ci: '[0.0623, 0.0892]', d: 0.409413, p: 3.573729e-21, holm: 1.072119e-20 },
  'DeepSeek V3': { n: 692, improved: 122, mean: 0.074002, ci: '[0.0601, 0.0887]', d: 0.389003, p: 3.635555e-22, holm: 1.454222e-21 },
  'Qwen3 Coder': { n: 692, improved: 94, mean: 0.062538, ci: '[0.0500, 0.0758]', d: 0.357628, p: 1.241974e-17, holm: 1.241974e-17 },
  'GPT-4o mini': { n: 692, improved: 102, mean: 0.056193, ci: '[0.0451, 0.0680]', d: 0.36867, p: 5.245206e-19, holm: 1.049041e-18 },
};

const interval = (lo: number | null, hi: number | null, decimals: number): string =>
  `[${lo!.toFixed(decimals)}, ${hi!.toFixed(decimals)}]`;

describe('published scores reproduce the thesis notebook', () => {
  it('is the stored data: nothing unscorable, tiers as collected', () => {
    const scores = loadScores('published');
    expect(scores.kind).toBe('stored-as-published');
    expect(scores.unscorable).toEqual([]);
    expect(scores.rows.filter((r) => r.tier !== r.experiment_tier)).toEqual([]);
    expect(scores.models.map((m) => m.label).sort()).toEqual(Object.keys(NOTEBOOK_RANKING).sort());
  });

  it('gives the all-tier ranking table (Figure 2): n, mean, interval, median, share above zero, exact match', () => {
    const scores = loadScores('published');
    for (const [label, ref] of Object.entries(NOTEBOOK_RANKING)) {
      const s = scores.stats.by_model.find((x) => x.model === modelId(scores, label))!;
      expect(s.n, label).toBe(ref.n);
      expectPrinted(s.f1_mean, ref.mean, 6, `${label} mean`);
      expect(interval(s.f1_ci_lo, s.f1_ci_hi, 3), label).toBe(ref.ci);
      expectPrinted(s.f1_median, ref.median, 6, `${label} median`);
      expectPrinted(s.f1_nonzero_share * 100, ref.nonzeroPct, 6, `${label} % non-zero`);
      expectPrinted(s.exact_rate * 100, ref.emPct, 6, `${label} EM%`);
      expectPrinted(s.topk_f1_mean, ref.topkMean, 6, `${label} top-k mean`);
      expect(interval(s.topk_f1_ci_lo, s.topk_f1_ci_hi, 3), label).toBe(ref.topkCi);
    }
  });

  it('gives the GOLD-tier ranking table', () => {
    const scores = loadScores('published');
    for (const [label, ref] of Object.entries(NOTEBOOK_GOLD)) {
      const s = scores.stats.by_model_tier.find((x) => x.model === modelId(scores, label) && x.tier === 'GOLD')!;
      expect(s.n, label).toBe(ref.n);
      expectPrinted(s.f1_mean, ref.mean, 6, `${label} mean`);
      expect(interval(s.f1_ci_lo, s.f1_ci_hi, 3), label).toBe(ref.ci);
      expectPrinted(s.f1_median, ref.median, 6, `${label} median`);
      expectPrinted(s.f1_nonzero_share * 100, ref.nonzeroPct, 6, `${label} % non-zero`);
      expectPrinted(s.exact_rate * 100, ref.emPct, 6, `${label} EM%`);
    }
  });

  it('gives the per-level means and counts of Figure 3, and the completeness grid', () => {
    const scores = loadScores('published');
    for (const [label, byLevel] of Object.entries(FIGURE3_MEANS)) {
      for (const [opt, printed] of Object.entries(byLevel)) {
        const cell = scores.stats.by_model_level.find((x) => x.model === modelId(scores, label) && x.opt === opt)!;
        expectPrinted(cell.f1_mean, printed!, 3, `${label} ${opt}`);
      }
    }
    for (const { id: model, label } of scores.models) {
      const grid = GRID[label] ?? GRID.default!;
      const perLevel = LEVELS.map((opt) => scores.stats.by_model_level.find((x) => x.model === model && x.opt === opt)!.n);
      expect(perLevel, label).toEqual(LEVELS.map((_, i) => grid.GOLD![i]! + grid.SILVER![i]! + grid.BRONZE![i]!));
      for (const tier of SCORED_TIERS) {
        const perTier = LEVELS.map(
          (opt) => scores.stats.by_model_level_tier.find((x) => x.model === model && x.opt === opt && x.tier === tier)?.n ?? 0,
        );
        expect(perTier, `${label} ${tier}`).toEqual(grid[tier]);
      }
    }
    const claude = modelId(scores, 'Claude Sonnet 4.5');
    expect(LEVELS.map((opt) => scores.stats.by_model_level.find((x) => x.model === claude && x.opt === opt)!.n)).toEqual([225, 161, 154, 152]);
    // Exact-match rate per level, as annotated in the figure ("7% EM" in all four Claude cells).
    for (const opt of LEVELS) {
      const cell = scores.stats.by_model_level.find((x) => x.model === claude && x.opt === opt)!;
      expect((cell.exact_rate * 100).toFixed(0)).toBe('7');
    }
  });

  it('gives the paired O0 → O3 analysis of Figure 3 with the notebook cohort', () => {
    const scores = loadScores('published');
    for (const [label, ref] of Object.entries(NOTEBOOK_PAIRED)) {
      const p = scores.stats.paired.find((x) => x.cohort === 'all_levels' && x.model === modelId(scores, label))!;
      expect(p.n_pairs, label).toBe(ref.n);
      expectPrinted(p.mean_delta, ref.delta, 6, `${label} mean delta`);
      expectPrinted(p.p_wilcoxon, ref.p, 6, `${label} Wilcoxon p`);
      expectPrinted(p.rank_biserial, ref.r, 6, `${label} rank-biserial r`);
      expectPrinted(p.p_holm, ref.holm, 6, `${label} Holm p`);
      expect(interval(p.ci_lo, p.ci_hi, 3), label).toBe(ref.ci);
      expect(p.n_degraded, `${label} degraded`).toBe(ref.degraded);
      expect(p.n_improved, `${label} improved`).toBe(ref.improved);
      expect(p.n_always_fail, `${label} always-fail`).toBe(ref.alwaysFail);
    }
    const deltas = scores.stats.paired.filter((x) => x.cohort === 'all_levels').map((x) => x.mean_delta);
    expect(Math.min(...deltas).toFixed(3)).toBe('-0.006');
    expect(Math.max(...deltas).toFixed(3)).toBe('0.033');
    const minHolm = Math.min(...scores.stats.paired.filter((x) => x.cohort === 'all_levels').map((x) => x.p_holm!));
    expect(minHolm.toFixed(3)).toBe('0.210');
  });

  it('gives the top-k uplift table of Figure 5', () => {
    const scores = loadScores('published');
    for (const [label, ref] of Object.entries(NOTEBOOK_UPLIFT)) {
      const u = scores.stats.uplift.find((x) => x.model === modelId(scores, label))!;
      expect(u.n, label).toBe(ref.n);
      expect(u.n_improved, label).toBe(ref.improved);
      expectPrinted(u.mean_uplift, ref.mean, 6, `${label} mean uplift`);
      expect(interval(u.ci_lo, u.ci_hi, 4), label).toBe(ref.ci);
      expectPrinted(u.cohens_d, ref.d, 6, `${label} Cohen's d`);
      expect(u.p_wilcoxon! / ref.p, `${label} Wilcoxon p`).toBeCloseTo(1, 5);
      expect(u.p_holm! / ref.holm, `${label} Holm p`).toBeCloseTo(1, 5);
    }
    const shares = scores.stats.uplift.map((u) => u.improved_share * 100);
    expect(Math.min(...shares).toFixed(1)).toBe('13.6');
    expect(Math.max(...shares).toFixed(1)).toBe('26.7');
  });

  it('counts the known defects of the stored scores instead of correcting them', () => {
    const scores = loadScores('published');
    const bundle = loadBundle('published');
    const counts = scores.provenance.counts;
    expect(counts).toMatchObject({
      stored_rows_scored_against_empty_ground_truth: 259,
      functions_scored_against_empty_ground_truth: 37,
      stored_rows_scored_against_another_name: 43,
      functions_scored_against_another_name: 9,
      stored_rows_with_stable_key_of_another_function: 43,
      stored_rows_with_wrong_metadata_tier: 41,
      stored_rows_with_experiment_tier_of_their_row: STORED_PREDICTIONS,
      tiered_functions_without_any_prediction: 0,
      tiered_function_model_pairs_without_prediction: 14,
    });
    // The same counts from the rows and the bundle.
    const names = new Map(bundle.functions.map((f) => [f.key, f.dwarf_function_name ?? '']));
    const empty = scores.rows.filter((r) => r.ground_truth === '');
    expect(empty).toHaveLength(259);
    expect(empty.every((r) => r.f1_top1 === 0 && r.f1_topk === 0 && r.stable_key.startsWith('_unstable'))).toBe(true);
    expect(empty.every((r) => names.get(r.key) === '' && r.tier === 'BRONZE')).toBe(true);
    expect(scores.rows.filter((r) => r.ground_truth !== '' && r.ground_truth !== names.get(r.key))).toHaveLength(43);
    expect(scores.rows.filter((r) => r.stable_key.startsWith('_unstable'))).toHaveLength(259);
    // The stored key has the column slot empty; the bundle's own key does not.
    const stableKeys = new Map(bundle.functions.map((f) => [f.key, f.stable_key]));
    expect(scores.rows.filter((r) => r.stable_key === stableKeys.get(r.key))).toHaveLength(0);
  });
});

// ── fix-replay: the review's preview ────────────────────────────────────────

/** out_07_after_fix_preview.txt: fix_mean, fix_median, fix_EM%, fix_GOLD, fix_O0, fix_O3 (3 decimals). */
const PREVIEW: Record<string, { mean: number; median: number; emPct: number; gold: number; o0: number; o3: number; formerlyEmpty: number }> = {
  'Claude Sonnet 4.5': { mean: 0.313, median: 0.333, emPct: 7.081, gold: 0.297, o0: 0.296, o3: 0.331, formerlyEmpty: 0.382 },
  'DeepSeek V3': { mean: 0.248, median: 0, emPct: 1.879, gold: 0.225, o0: 0.26, o3: 0.243, formerlyEmpty: 0.373 },
  'DeepSeek R1': { mean: 0.287, median: 0.286, emPct: 6.131, gold: 0.267, o0: 0.288, o3: 0.291, formerlyEmpty: 0.391 },
  'GPT-4o mini': { mean: 0.191, median: 0, emPct: 3.324, gold: 0.185, o0: 0.207, o3: 0.182, formerlyEmpty: 0.255 },
  'GPT-5.1': { mean: 0.284, median: 0.333, emPct: 3.035, gold: 0.273, o0: 0.278, o3: 0.305, formerlyEmpty: 0.304 },
  'Llama-3.1 70B': { mean: 0.24, median: 0, emPct: 3.035, gold: 0.224, o0: 0.243, o3: 0.24, formerlyEmpty: 0.316 },
  'Qwen3 Coder': { mean: 0.259, median: 0, emPct: 4.48, gold: 0.239, o0: 0.26, o3: 0.26, formerlyEmpty: 0.207 },
};

/** out_07: paired O0 vs O3 after rescoring, cohort = evaluable at O0 and O3 (4 decimals). */
const PREVIEW_PAIRED: Record<string, { n: number; delta: number; lo: number; hi: number; p: number; holm: number }> = {
  'Claude Sonnet 4.5': { n: 152, delta: 0.0004, lo: -0.0383, hi: 0.0391, p: 0.4664, holm: 0.7126 },
  'DeepSeek V3': { n: 152, delta: 0.0243, lo: -0.0062, hi: 0.0554, p: 0.0724, holm: 0.362 },
  'DeepSeek R1': { n: 150, delta: 0.0185, lo: -0.0255, hi: 0.0631, p: 0.1782, holm: 0.7126 },
  'GPT-4o mini': { n: 152, delta: 0.0293, lo: 0.0002, hi: 0.0605, p: 0.0231, holm: 0.1617 },
  'GPT-5.1': { n: 151, delta: 0.0086, lo: -0.0348, hi: 0.0507, p: 0.2664, holm: 0.7126 },
  'Llama-3.1 70B': { n: 152, delta: 0.0322, lo: -0.002, hi: 0.0669, p: 0.0361, holm: 0.2163 },
  'Qwen3 Coder': { n: 152, delta: 0.0163, lo: -0.026, hi: 0.0586, p: 0.1788, holm: 0.7126 },
};

describe('fix-replay scores reproduce the review preview', () => {
  it('scores all stored predictions: every row of the replay that has predictions is named and tiered', () => {
    const scores = loadScores('fix-replay');
    const bundle = loadBundle('fix-replay');
    expect(scores.kind).toBe('rescored');
    expect(scores.unscorable).toEqual([]);
    expect(scores.provenance.counts).toMatchObject({
      unscorable_no_function_row: 0,
      unscorable_no_ground_truth_name: 0,
      unscorable_no_tier: 0,
    });
    // Tier, stable key and ground truth are the bundle row's.
    const functions = new Map(bundle.functions.map((f) => [f.key, f]));
    const off = scores.rows.filter((r) => {
      const f = functions.get(r.key)!;
      return r.tier !== f.confidence_tier || r.stable_key !== f.stable_key || r.ground_truth !== f.dwarf_function_name;
    });
    expect(off).toEqual([]);
  });

  it('gives the per-model means, medians, exact-match rates, GOLD means and level means after the fix', () => {
    const scores = loadScores('fix-replay');
    for (const [label, ref] of Object.entries(PREVIEW)) {
      const model = modelId(scores, label);
      const all = scores.stats.by_model.find((x) => x.model === model)!;
      expectPrinted(all.f1_mean, ref.mean, 3, `${label} mean`);
      expectPrinted(all.f1_median, ref.median, 3, `${label} median`);
      expectPrinted(all.exact_rate * 100, ref.emPct, 3, `${label} EM%`);
      const gold = scores.stats.by_model_tier.find((x) => x.model === model && x.tier === 'GOLD')!;
      expectPrinted(gold.f1_mean, ref.gold, 3, `${label} GOLD mean`);
      const level = (opt: string): number => scores.stats.by_model_level.find((x) => x.model === model && x.opt === opt)!.f1_mean;
      expectPrinted(level('O0'), ref.o0, 3, `${label} O0`);
      expectPrinted(level('O3'), ref.o3, 3, `${label} O3`);
    }
  });

  it('gives the tier relabelling of the stored predictions: 455 leave BRONZE', () => {
    const scores = loadScores('fix-replay');
    const table = Object.fromEntries(scores.stats.tier_relabel.map((t) => [`${t.experiment_tier}>${t.tier}`, t.n]));
    expect(table).toEqual({ 'BRONZE>BRONZE': 105, 'BRONZE>GOLD': 392, 'BRONZE>SILVER': 63, 'GOLD>GOLD': 3451, 'SILVER>SILVER': 826 });
    expect(scores.provenance.counts.scored_in_another_tier_than_their_experiment).toBe(455);
    expect(scores.rows.filter((r) => r.tier !== r.experiment_tier)).toHaveLength(455);
  });

  it('gives the paired O0 → O3 analysis of the preview (cohort: evaluable at O0 and O3)', () => {
    const scores = loadScores('fix-replay');
    for (const [label, ref] of Object.entries(PREVIEW_PAIRED)) {
      const p = scores.stats.paired.find((x) => x.cohort === 'o0_o3' && x.model === modelId(scores, label))!;
      expect(p.n_pairs, label).toBe(ref.n);
      expectPrinted(p.mean_delta, ref.delta, 4, `${label} mean delta`);
      expectPrinted(p.ci_lo, ref.lo, 4, `${label} CI low`);
      expectPrinted(p.ci_hi, ref.hi, 4, `${label} CI high`);
      expectPrinted(p.p_wilcoxon, ref.p, 4, `${label} one-sided p`);
      expectPrinted(p.p_holm, ref.holm, 4, `${label} Holm p`);
    }
    // "delta range 0.000 .. 0.032 | min Holm p 0.162" holds for both cohorts.
    for (const cohort of PAIRED_COHORTS) {
      const results = scores.stats.paired.filter((x) => x.cohort === cohort);
      expect(Math.min(...results.map((x) => x.mean_delta)).toFixed(3), cohort).toBe('0.000');
      expect(Math.max(...results.map((x) => x.mean_delta)).toFixed(3), cohort).toBe('0.032');
      expect(Math.min(...results.map((x) => x.p_holm!)).toFixed(3), cohort).toBe('0.162');
    }
    // GPT-4o mini's unadjusted interval no longer contains zero (review N10).
    const mini = scores.stats.paired.find((x) => x.cohort === 'o0_o3' && x.model === modelId(scores, 'GPT-4o mini'))!;
    expect(mini.ci_lo!).toBeGreaterThan(0);
  });

  it('lists the nine one-byte functions that are tiered only here and have no prediction; 77 pairs are missing', () => {
    const scores = loadScores('fix-replay');
    const none = scores.missing_predictions.filter((m) => m.has_no_prediction);
    expect(none.map((m) => `${m.opt} ${m.dwarf_function_name}`)).toEqual([
      'O1 shut_exit', 'O1 err_exit', 'O1 proc_exit', 'O1 ready_exit', 'O1 auth_exit', 'O1 conn_exit', 'O1 idle_exit',
      'O2 idle_exit', 'O3 idle_exit',
    ]);
    expect(none.every((m) => m.test_case === 't12_state_machine' && m.tier === 'GOLD' && m.dwarf_total_range_bytes === 1)).toBe(true);
    expect(scores.provenance.counts.tiered_functions_without_any_prediction).toBe(9);
    // 9 x 7 never asked, 7 lost to the job-id collision, 7 DeepSeek R1 answers never stored.
    expect(scores.provenance.counts.tiered_function_model_pairs_without_prediction).toBe(77);
  });

  it('differs from the stored scores only where the ground truth differs', () => {
    const published = loadScores('published');
    const replay = loadScores('fix-replay');
    const stored = new Map(published.rows.map((r) => [`${r.key}|${r.model}`, r]));
    expect(replay.rows.map((r) => `${r.key}|${r.model}`).sort()).toEqual([...stored.keys()].sort());

    let otherGroundTruth = 0;
    const changedWithSameName: unknown[] = [];
    const formerlyEmpty: ScoreRow[] = [];
    for (const r of replay.rows) {
      const s = stored.get(`${r.key}|${r.model}`)!;
      if (s.ground_truth === '') formerlyEmpty.push(r);
      if (s.ground_truth !== r.ground_truth) {
        otherGroundTruth += 1;
      } else if (
        s.f1_top1 !== r.f1_top1 || s.f1_topk !== r.f1_topk || s.exact_top1 !== r.exact_top1 ||
        s.exact_topk !== r.exact_topk || s.best_index !== r.best_index || s.uplift !== r.uplift
      ) {
        changedWithSameName.push({ stored: s, rescored: r });
      }
    }
    expect(changedWithSameName).toEqual([]);
    // 259 scored against nothing + 43 scored against another program's name.
    expect(otherGroundTruth).toBe(302);
    expect(replay.provenance.counts.scored_with_another_ground_truth_than_stored).toBe(302);

    // "mean F1 of the 259 formerly empty-GT predictions once scored against recovered names: 0.318"
    expect(formerlyEmpty).toHaveLength(259);
    expectPrinted(mean(formerlyEmpty.map((r) => r.f1_top1)), 0.318, 3, 'formerly empty-GT mean');
    for (const [label, ref] of Object.entries(PREVIEW)) {
      const own = formerlyEmpty.filter((r) => r.model === modelId(replay, label));
      expect(own, label).toHaveLength(37);
      expectPrinted(mean(own.map((r) => r.f1_top1)), ref.formerlyEmpty, 3, `${label} formerly empty-GT mean`);
    }
  });
});

// ── the validator itself ────────────────────────────────────────────────────

describe('validateScoresFile', () => {
  const broken = (mutate: (file: ScoresFile) => void): (() => ScoresFile) => {
    const copy = structuredClone(loadScores('fix-replay'));
    mutate(copy);
    return () => validateScoresFile(copy, 'x.scores.json');
  };

  it('accepts the file unchanged', () => {
    expect(broken(() => {})).not.toThrow();
  });

  it('names the path of a missing, an unexpected and a mistyped field', () => {
    expect(broken((f) => delete (f.rows[2] as Partial<ScoreRow>).uplift)).toThrow(
      'x.scores.json.rows[2]: fields do not match the scores schema (missing: uplift; unexpected: none)',
    );
    expect(broken((f) => ((f.stats as unknown as Record<string, unknown>).extra = []))).toThrow(
      'x.scores.json.stats: fields do not match the scores schema (missing: none; unexpected: extra)',
    );
    expect(broken((f) => (f.rows[3]!.f1_top1 = 1.5))).toThrow('x.scores.json.rows[3].f1_top1: expected a number between 0 and 1, got 1.5');
    expect(broken((f) => ((f.rows[0] as unknown as Record<string, unknown>).exact_top1 = 'yes'))).toThrow(
      'x.scores.json.rows[0].exact_top1: expected a boolean, got "yes"',
    );
    expect(broken((f) => ((f.stats.paired[1] as unknown as Record<string, unknown>).mean_delta = null))).toThrow(
      'x.scores.json.stats.paired[1].mean_delta: expected a finite number, got null',
    );
    expect(broken((f) => ((f.provenance.counts as Record<string, unknown>).scored = 1.5))).toThrow(
      'x.scores.json.provenance.counts.scored: expected a non-negative integer, got 1.5',
    );
  });

  it('rejects values outside the schema\'s vocabularies', () => {
    expect(broken((f) => ((f.rows[0] as unknown as Record<string, unknown>).tier = ''))).toThrow(
      'x.scores.json.rows[0].tier: expected one of GOLD, SILVER, BRONZE, got ""',
    );
    expect(broken((f) => ((f.rows[0] as unknown as Record<string, unknown>).opt = 'Os'))).toThrow('x.scores.json.rows[0].opt');
    expect(broken((f) => ((f as unknown as Record<string, unknown>).kind = 'corrected'))).toThrow('x.scores.json.kind');
    expect(broken((f) => ((f.stats.paired[0] as unknown as Record<string, unknown>).cohort = 'o1_o3'))).toThrow(
      'x.scores.json.stats.paired[0].cohort',
    );
    expect(broken((f) => ((f as unknown as Record<string, unknown>).schema_version = 2))).toThrow('x.scores.json.schema_version');
  });

  it('rejects a file whose parts disagree', () => {
    expect(broken((f) => (f.stats.by_model[0]!.model = 'nope'))).toThrow(
      'x.scores.json.stats.by_model[0].model: "nope" is not one of the file\'s models',
    );
    expect(broken((f) => f.rows.push(structuredClone(f.rows[0]!)))).toThrow(/x\.scores\.json\.rows\[4837\]: second entry for key/);
    expect(broken((f) => f.rows.pop())).toThrow('x.scores.json.provenance.counts.scored: is 4837, but the file holds 4836');
    expect(broken((f) => f.models.push({ ...f.models[0]! }))).toThrow('x.scores.json.models[7].id');
    expect(broken((f) => delete (f.provenance.counts as Record<string, unknown>).tiered_functions_without_any_prediction)).toThrow(
      'x.scores.json.provenance.counts.tiered_functions_without_any_prediction: missing',
    );
  });
});
