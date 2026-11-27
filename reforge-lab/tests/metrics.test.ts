/**
 * The Metrics-view selectors on the real scores files, with the numbers
 * measured on them, and the scores loading states.
 *
 * Reference values these were compared with (none was used to tune anything):
 *   published   Claude Sonnet 4.5 per level 0.296 / 0.311 / 0.278 / 0.278, n 225 / 161 / 154 / 152;
 *               overall means 0.292 / 0.266 / 0.264 / 0.246 / 0.227 / 0.222 / 0.177;
 *               paired (all four levels) −0.0065 (GPT-5.1) … +0.0328 (Llama-3.1 70B), minimum Holm p 0.210
 *   fix-replay  Claude Sonnet 4.5 per level 0.296 / 0.311 / 0.322 / 0.331;
 *               overall means, file order, 0.313 / 0.287 / 0.248 / 0.191 / 0.284 / 0.240 / 0.259;
 *               paired (-O0 and -O3) +0.0004 … +0.0322, minimum Holm p 0.162
 *
 * The selectors compute no statistic, so every expectation is a value of the file.
 */
import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { LEVELS } from '../src/core/bundle.ts';
import {
  TIER_FILTERS,
  cohortPairs,
  formatF1,
  formatInterval,
  formatP,
  formatShare,
  formatSigned,
  kindLabel,
  modelLabels,
  modelLevelTable,
  modelOrder,
  pairCells,
  pairKind,
  pairResolver,
  pairedAxisExtent,
  pairedByModel,
  programTable,
  scoreIndex,
  scoresFacts,
  upliftSeries,
} from '../src/core/metrics.ts';
import { PAIRED_COHORTS, validateScoresFile, validateScoresIndex } from '../src/core/scores.ts';
import type { PairedCohort, ScoresFile, ScoresIndex } from '../src/core/scores.ts';
import { resolveScoresState, scoresEntry } from '../src/state/scoresState.ts';
import type { Fetched } from '../src/state/scoresState.ts';
import { DATA_DIR, loadBundle } from './helpers.ts';

const cache = new Map<string, ScoresFile>();
function loadScores(id: string): ScoresFile {
  let scores = cache.get(id);
  if (!scores) {
    scores = validateScoresFile(JSON.parse(readFileSync(path.join(DATA_DIR, `${id}.scores.json`), 'utf8')), `${id}.scores.json`);
    cache.set(id, scores);
  }
  return scores;
}
function loadScoresIndex(): ScoresIndex {
  return validateScoresIndex(JSON.parse(readFileSync(path.join(DATA_DIR, 'scores-index.json'), 'utf8')), 'scores-index.json');
}

interface Expected {
  /** Labels in the order of the all-tier mean, with n and that mean to three decimals. */
  order: [string, number, string][];
  /** Per tier filter: the first row's level cells as `mean/n`, null where the file has no cell. */
  claudeLevels: Record<string, (string | null)[]>;
  claudeOverall: Record<string, [number, string]>;
  /** Per cohort, in model order: [pairs, mean delta, Holm p]. */
  paired: Record<PairedCohort, [number, string, string][]>;
  /** Per cohort, in model order: [marks, functions, the (0, 0) pile, marks of five and more]. */
  cells: Record<PairedCohort, [number, number, number, number][]>;
  /** Pairs whose key equals the bundle row's stable key, and pairs whose key names another function than the resolved row. */
  resolved: { pairs: number; sameKey: number; otherName: number };
  /** In model order: [ECDF steps, share at uplift 0, improved share, mean uplift, Holm p]. */
  uplift: [number, string, string, string, string][];
  programs: [string, number, string, string][];
  programsFirstModel: [string, number, string, string][];
  facts: string[];
  missing: string;
}

const EXPECTED: Record<string, Expected> = {
  published: {
    order: [
      ['Claude Sonnet 4.5', 692, '0.292'],
      ['GPT-5.1', 692, '0.266'],
      ['DeepSeek R1', 685, '0.264'],
      ['Qwen3 Coder', 692, '0.246'],
      ['DeepSeek V3', 692, '0.227'],
      ['Llama-3.1 70B', 692, '0.222'],
      ['GPT-4o mini', 692, '0.177'],
    ],
    claudeLevels: {
      all: ['0.296/225', '0.311/161', '0.278/154', '0.278/152'],
      GOLD: ['0.287/196', '0.300/121', '0.297/92', '0.319/85'],
      SILVER: ['0.360/29', '0.413/23', '0.338/32', '0.328/34'],
      BRONZE: [null, '0.255/17', '0.154/30', '0.120/33'],
    },
    claudeOverall: { all: [692, '0.292'], GOLD: [494, '0.297'], SILVER: [118, '0.355'], BRONZE: [80, '0.161'] },
    paired: {
      all_levels: [[127, '−0.0021', '1.000'], [125, '−0.0065', '1.000'], [122, '+0.0247', '0.565'], [126, '−0.0020', '1.000'], [126, '+0.0312', '0.210'], [125, '+0.0328', '0.265'], [127, '+0.0277', '0.232']],
      o0_o3: [[128, '−0.0021', '1.000'], [128, '−0.0037', '1.000'], [128, '+0.0337', '0.318'], [129, '−0.0019', '1.000'], [129, '+0.0274', '0.318'], [128, '+0.0320', '0.318'], [129, '+0.0273', '0.271']],
    },
    cells: {
      all_levels: [[32, 127, 48, 5], [40, 125, 34, 5], [38, 122, 47, 4], [26, 126, 55, 6], [28, 126, 57, 4], [25, 125, 60, 4], [29, 127, 71, 3]],
      o0_o3: [[32, 128, 48, 5], [40, 128, 34, 5], [40, 128, 49, 5], [26, 129, 57, 6], [28, 129, 58, 4], [25, 128, 61, 4], [29, 129, 73, 3]],
    },
    // The stored key carries an empty column slot, so it never equals the bundle's; two pairs (five models lost
    // t01 array_range, two lost t02 run_arith_tests to one job id) carry the key of the other function.
    resolved: { pairs: 899, sameKey: 0, otherName: 2 },
    uplift: [
      [21, '0.7471', '25.3 %', '0.116', '3.4e-30'],
      [32, '0.7370', '26.3 %', '0.080', '3.2e-31'],
      [29, '0.7328', '26.7 %', '0.094', '2.2e-31'],
      [13, '0.8642', '13.6 %', '0.063', '1.2e-17'],
      [15, '0.8237', '17.6 %', '0.074', '1.5e-21'],
      [13, '0.8338', '16.6 %', '0.075', '1.1e-20'],
      [16, '0.8526', '14.7 %', '0.056', '1.0e-18'],
    ],
    programs: [
      ['t01_crossfile_calls', 275, '0.528', '0.648'], ['t13_goto_labels', 231, '0.378', '0.489'], ['t08_loop_heavy', 447, '0.361', '0.428'],
      ['t09_string_format', 272, '0.332', '0.401'], ['t02_shared_header_macros', 194, '0.317', '0.397'], ['t05_fptr_callbacks', 280, '0.306', '0.373'],
      ['t14_anon_aggregates', 273, '0.292', '0.399'], ['t06_recursion_inline', 252, '0.274', '0.347'], ['t03_header_dominant', 189, '0.260', '0.386'],
      ['t10_math_libm', 336, '0.221', '0.302'], ['t07_switch_parser', 315, '0.216', '0.313'], ['t04_static_dup_names', 203, '0.138', '0.303'],
      ['t12_state_machine', 774, '0.123', '0.154'], ['t11_mixed_stress', 544, '0.122', '0.192'], ['t15_deep_nesting', 252, '0.036', '0.112'],
    ],
    programsFirstModel: [['t01_crossfile_calls', 39, '0.662', '0.777'], ['t08_loop_heavy', 64, '0.452', '0.519'], ['t05_fptr_callbacks', 40, '0.413', '0.465']],
    facts: [
      '4,837 of 4,837 stored predictions are scored, by 7 models on 693 functions; 0 could not be scored.',
      "Known defects, counted and not corrected: 259 predictions on 37 functions were scored against an empty name (their F1 is 0 by construction), and 43 predictions on 9 functions against another function's name.",
      'The tier is the tier of the experiment a prediction was collected in; the stored stable key is that of another function on 43 rows.',
    ],
    missing: '14 (function, model) pairs have no prediction, out of 693 tiered functions × 7 models; 0 tiered functions have none from any model.',
  },
  'fix-replay': {
    order: [
      ['Claude Sonnet 4.5', 692, '0.313'],
      ['DeepSeek R1', 685, '0.287'],
      ['GPT-5.1', 692, '0.284'],
      ['Qwen3 Coder', 692, '0.259'],
      ['DeepSeek V3', 692, '0.248'],
      ['Llama-3.1 70B', 692, '0.240'],
      ['GPT-4o mini', 692, '0.191'],
    ],
    claudeLevels: {
      all: ['0.296/225', '0.311/161', '0.322/154', '0.331/152'],
      GOLD: ['0.287/196', '0.288/134', '0.300/113', '0.324/107'],
      SILVER: ['0.360/29', '0.413/23', '0.371/36', '0.341/39'],
      BRONZE: [null, '0.500/4', '0.467/5', '0.389/6'],
    },
    claudeOverall: { all: [692, '0.313'], GOLD: [550, '0.297'], SILVER: [127, '0.367'], BRONZE: [15, '0.444'] },
    paired: {
      all_levels: [[152, '+0.0004', '0.794'], [145, '+0.0130', '0.794'], [151, '+0.0086', '0.794'], [152, '+0.0163', '0.715'], [152, '+0.0243', '0.362'], [152, '+0.0322', '0.216'], [152, '+0.0293', '0.162']],
      o0_o3: [[152, '+0.0004', '0.713'], [150, '+0.0185', '0.713'], [151, '+0.0086', '0.713'], [152, '+0.0163', '0.713'], [152, '+0.0243', '0.362'], [152, '+0.0322', '0.216'], [152, '+0.0293', '0.162']],
    },
    cells: {
      all_levels: [[35, 152, 56, 6], [43, 145, 51, 5], [41, 151, 40, 7], [29, 152, 66, 7], [32, 152, 66, 6], [27, 152, 71, 5], [30, 152, 84, 3]],
      o0_o3: [[35, 152, 56, 6], [44, 150, 54, 5], [41, 151, 40, 7], [29, 152, 66, 7], [32, 152, 66, 6], [27, 152, 71, 5], [30, 152, 84, 3]],
    },
    resolved: { pairs: 1061, sameKey: 1061, otherName: 0 },
    uplift: [
      [21, '0.7312', '26.9 %', '0.121', '5.3e-32'],
      [29, '0.7124', '28.8 %', '0.102', '1.1e-33'],
      [34, '0.7211', '27.9 %', '0.086', '5.0e-33'],
      [13, '0.8439', '15.6 %', '0.072', '6.6e-20'],
      [15, '0.8136', '18.6 %', '0.079', '1.0e-22'],
      [14, '0.8179', '18.2 %', '0.082', '1.7e-22'],
      [16, '0.8425', '15.8 %', '0.061', '6.6e-20'],
    ],
    programs: [
      ['t01_crossfile_calls', 275, '0.576', '0.704'], ['t13_goto_labels', 231, '0.388', '0.498'], ['t08_loop_heavy', 447, '0.387', '0.460'],
      ['t06_recursion_inline', 252, '0.385', '0.477'], ['t09_string_format', 272, '0.332', '0.401'], ['t02_shared_header_macros', 194, '0.317', '0.395'],
      ['t05_fptr_callbacks', 280, '0.315', '0.387'], ['t14_anon_aggregates', 273, '0.292', '0.399'], ['t03_header_dominant', 189, '0.260', '0.407'],
      ['t10_math_libm', 336, '0.241', '0.331'], ['t07_switch_parser', 315, '0.234', '0.347'], ['t11_mixed_stress', 544, '0.139', '0.213'],
      ['t04_static_dup_names', 203, '0.138', '0.303'], ['t12_state_machine', 774, '0.135', '0.174'], ['t15_deep_nesting', 252, '0.036', '0.112'],
    ],
    programsFirstModel: [['t01_crossfile_calls', 39, '0.703', '0.818'], ['t08_loop_heavy', 64, '0.484', '0.554'], ['t06_recursion_inline', 36, '0.479', '0.636']],
    facts: [
      '4,837 of 4,837 stored predictions are scored, by 7 models on 693 functions; 0 could not be scored.',
      'No model was called. 302 predictions have another ground-truth name than the one they were stored with, 163 another top-1 F1, and 455 sit in another tier than the experiment that collected them.',
    ],
    missing: '77 (function, model) pairs have no prediction, out of 702 tiered functions × 7 models; 9 tiered functions have none from any model.',
  },
};

describe.each(Object.keys(EXPECTED))('metrics selectors on %s', (id) => {
  const scores = loadScores(id);
  const bundle = loadBundle(id);
  const want = EXPECTED[id]!;
  const order = modelOrder(scores);
  const labels = modelLabels(scores);

  describe('A · model × level', () => {
    it('orders the models by their all-tier mean and keeps that order under every tier filter', () => {
      const all = modelLevelTable(scores, 'all');
      expect(all.map((r) => [r.label, r.overall!.n, formatF1(r.overall!.f1_mean)])).toEqual(want.order);
      expect(all.map((r) => r.model)).toEqual(order);
      for (const tier of TIER_FILTERS) expect(modelLevelTable(scores, tier).map((r) => r.model)).toEqual(order);
      const means = all.map((r) => r.overall!.f1_mean);
      expect([...means].sort((a, b) => b - a)).toEqual(means);
    });

    it('hands out the file\'s cells unchanged, and null where the file has none', () => {
      for (const tier of TIER_FILTERS) {
        const first = modelLevelTable(scores, tier)[0]!;
        expect(first.label).toBe('Claude Sonnet 4.5');
        expect([first.overall!.n, formatF1(first.overall!.f1_mean)]).toEqual(want.claudeOverall[tier]);
        expect(LEVELS.map((l) => (first.levels[l] ? `${formatF1(first.levels[l].f1_mean)}/${first.levels[l].n}` : null))).toEqual(want.claudeLevels[tier]);
      }
      // Identity, not copies: nothing is recomputed on the way.
      const row = modelLevelTable(scores, 'all')[0]!;
      expect(row.overall).toBe(scores.stats.by_model.find((s) => s.model === row.model));
      expect(row.levels.O2).toBe(scores.stats.by_model_level.find((s) => s.model === row.model && s.opt === 'O2'));
      const gold = modelLevelTable(scores, 'GOLD')[3]!;
      expect(gold.overall).toBe(scores.stats.by_model_tier.find((s) => s.model === gold.model && s.tier === 'GOLD'));
      expect(gold.levels.O3).toBe(scores.stats.by_model_level_tier.find((s) => s.model === gold.model && s.opt === 'O3' && s.tier === 'GOLD'));
      // No BRONZE prediction exists at -O0 in either dataset.
      expect(modelLevelTable(scores, 'BRONZE').every((r) => r.levels.O0 === null && r.overall !== null)).toBe(true);
    });

    it('gives the paired result per model and cohort, independent of any tier', () => {
      for (const cohort of PAIRED_COHORTS) {
        const paired = pairedByModel(scores, cohort);
        expect(paired.map((p) => p!.model)).toEqual(order);
        expect(paired.map((p) => [p!.n_pairs, formatSigned(p!.mean_delta), formatP(p!.p_holm)])).toEqual(want.paired[cohort]);
        paired.forEach((p) => expect(p).toBe(scores.stats.paired.find((x) => x.cohort === cohort && x.model === p!.model)));
      }
    });

    it('draws both cohorts on one axis around 0 that holds every interval', () => {
      const extent = pairedAxisExtent(scores);
      expect(extent).toBe(0.1);
      for (const p of scores.stats.paired) {
        expect(Math.max(Math.abs(p.mean_delta), Math.abs(p.ci_lo!), Math.abs(p.ci_hi!))).toBeLessThanOrEqual(extent);
      }
    });
  });

  describe('B · per-function pairs', () => {
    it('puts the functions of a cohort on one mark per distinct pair of scores', () => {
      for (const cohort of PAIRED_COHORTS) {
        const measured = order.map((model) => {
          const cells = pairCells(cohortPairs(scores, cohort, model));
          return [
            cells.length,
            cells.reduce((n, c) => n + c.count, 0),
            cells.find((c) => c.f1_o0 === 0 && c.f1_o3 === 0)?.count ?? 0,
            cells.filter((c) => c.count >= 5).length,
          ];
        });
        expect(measured, cohort).toEqual(want.cells[cohort]);
      }
    });

    it('shows the cohort the paired result is about: mark styles add up to the file\'s counts', () => {
      const tolerance = scores.provenance.method.zero_tolerance;
      for (const cohort of PAIRED_COHORTS) {
        pairedByModel(scores, cohort).forEach((result) => {
          const pairs = cohortPairs(scores, cohort, result!.model);
          expect(pairs).toHaveLength(result!.n_pairs);
          const byKind = { worse: 0, better: 0, same: 0, fail: 0 };
          for (const cell of pairCells(pairs)) {
            byKind[pairKind(cell, tolerance)] += cell.count;
            expect(cell.stableKeys).toHaveLength(cell.count);
          }
          expect([byKind.worse, byKind.better, byKind.same + byKind.fail, byKind.fail]).toEqual([
            result!.n_degraded, result!.n_improved, result!.n_unchanged, result!.n_always_fail,
          ]);
        });
      }
      // `all_levels` is the flagged subset of the listed pairs.
      const model = order[2]!;
      expect(cohortPairs(scores, 'all_levels', model)).toEqual(cohortPairs(scores, 'o0_o3', model).filter((p) => p.at_all_levels));
    });

    it('orders the marks by F1 at -O0, then at -O3, and keeps every function', () => {
      const pairs = cohortPairs(scores, 'o0_o3', order[0]!);
      const cells = pairCells(pairs);
      for (let i = 1; i < cells.length; i++) {
        const a = cells[i - 1]!;
        const b = cells[i]!;
        expect(a.f1_o0 < b.f1_o0 || (a.f1_o0 === b.f1_o0 && a.f1_o3 < b.f1_o3)).toBe(true);
      }
      expect(cells.flatMap((c) => c.stableKeys).sort()).toEqual(pairs.map((p) => p.stable_key).sort());
    });

    it('resolves every pair to a bundle row through the score rows, by key', () => {
      const resolve = pairResolver(scores, bundle);
      let sameKey = 0;
      let otherName = 0;
      for (const p of scores.stats.pairs) {
        const ref = resolve(p.model, p.stable_key);
        expect(ref.row, p.stable_key).not.toBeNull();
        expect(ref.row!.opt).toBe('O0');
        // The row is the one the model's -O0 prediction was made for.
        expect(bundle.predictions.by_key[ref.row!.key]![p.model]).toBeDefined();
        if (ref.row!.stable_key === p.stable_key) sameKey += 1;
        if ((ref.row!.dwarf_function_name ?? '').toLowerCase() !== p.stable_key.split('|').at(-1)) otherName += 1;
      }
      expect({ pairs: scores.stats.pairs.length, sameKey, otherName }).toEqual(want.resolved);
      expect(resolve(order[0]!, 'no such key')).toEqual({ stableKey: 'no such key', row: null });
    });
  });

  describe('C · top-k uplift', () => {
    it('passes the file\'s ECDF steps through untouched, with the table beside them', () => {
      const series = upliftSeries(scores);
      expect(series.map((s) => s.model)).toEqual(order);
      expect(
        series.map((s) => [s.xs.length, s.shares[0]!.toFixed(4), formatShare(s.result!.improved_share), formatF1(s.result!.mean_uplift), formatP(s.result!.p_holm)]),
      ).toEqual(want.uplift);
      for (const s of series) {
        const points = scores.stats.uplift_ecdf.filter((p) => p.model === s.model);
        expect(s.xs).toEqual(points.map((p) => p.uplift));
        expect(s.shares).toEqual(points.map((p) => p.cum_share));
        expect(s.result).toBe(scores.stats.uplift.find((u) => u.model === s.model));
        expect([s.xs[0], s.shares.at(-1)]).toEqual([0, 1]);
        // What the line starts at is what the table calls "not improved".
        expect(s.shares[0]).toBeCloseTo(1 - s.result!.improved_share, 12);
      }
    });
  });

  describe('D · per program', () => {
    it('sorts the programs by mean top-1 F1, pooled and for one model', () => {
      const pooled = programTable(scores, null);
      expect(pooled.map((p) => [p.test_case, p.n, formatF1(p.f1_mean), formatF1(p.topk_f1_mean)])).toEqual(want.programs);
      expect([...pooled].sort((a, b) => a.test_case.localeCompare(b.test_case))).toEqual(scores.stats.by_program);
      const one = programTable(scores, order[0]!);
      expect(one).toHaveLength(15);
      expect(one.slice(0, 3).map((p) => [p.test_case, p.n, formatF1(p.f1_mean), formatF1(p.topk_f1_mean)])).toEqual(want.programsFirstModel);
      expect(one.every((p) => (p as { model?: string }).model === order[0])).toBe(true);
      // The exported lists are left in their own order.
      expect(scores.stats.by_program.map((p) => p.test_case)).toEqual([...scores.stats.by_program.map((p) => p.test_case)].sort());
    });
  });

  describe('what the scores are', () => {
    it('states the kind and the counts of the file', () => {
      const facts = scoresFacts(scores);
      expect(facts.kind).toBe(scores.kind);
      expect(facts.lines).toEqual(want.facts);
      expect(facts.missing).toBe(want.missing);
      expect(facts.method).toBe(
        `scorer 2.0.0 · rescore ${scores.provenance.rescore_version} · 95 % bootstrap intervals, 10,000 resamples, seed 42 · generated ${scores.provenance.generated_at}`,
      );
      expect(kindLabel(scores.kind)).toBe(id === 'published' ? 'stored score, as published' : 'rescored');
    });

    it('says so when the file lacks a count instead of deriving it', () => {
      const copy = structuredClone(scores);
      delete copy.provenance.counts.functions_with_scores;
      expect(scoresFacts(copy).lines[0]).toContain('(no count "functions_with_scores" in the file)');
    });
  });

  describe('Function view', () => {
    it('finds a score row by bundle key and model', () => {
      const find = scoreIndex(scores);
      for (const row of [scores.rows[0]!, scores.rows[2500]!, scores.rows.at(-1)!]) expect(find(row.key, row.model)).toBe(row);
      expect(find(scores.rows[0]!.key, 'no such model')).toBeUndefined();
      // Every stored prediction of the bundle has its score.
      let found = 0;
      for (const [key, byModel] of Object.entries(bundle.predictions.by_key)) {
        for (const model of Object.keys(byModel)) if (find(key, model)) found += 1;
      }
      expect(found).toBe(4837);
      expect(labels.get('openai/gpt-4o-mini')).toBe('GPT-4o mini');
    });
  });
});

describe('formatting', () => {
  it('prints scores, shares, signed differences, p-values and intervals', () => {
    expect([formatF1(0.2965), formatF1(null), formatF1(undefined)]).toEqual(['0.296', '–', '–']);
    expect([formatShare(0.0708), formatShare(0.4971, 0), formatShare(null)]).toEqual(['7.1 %', '50 %', '–']);
    expect([formatSigned(0.0328), formatSigned(-0.006495), formatSigned(-0.00001), formatSigned(0), formatSigned(null)]).toEqual([
      '+0.0328', '−0.0065', '0.0000', '0.0000', '–',
    ]);
    expect([formatP(0.209529), formatP(1), formatP(0.00049), formatP(3.374094e-30), formatP(0), formatP(null)]).toEqual([
      '0.210', '1.000', '4.9e-4', '3.4e-30', '0', '–',
    ]);
    expect(formatInterval(0.267, 0.317, formatF1)).toBe('[0.267, 0.317]');
    expect(formatInterval(null, 0.3, formatF1)).toBe('no interval');
  });
});

// ── Loading states ──────────────────────────────────────────────────────────

describe('scores state', () => {
  const index = loadScoresIndex();
  const ready: Fetched<ScoresIndex> = { status: 'ready', value: index };
  const scores = loadScores('published');
  const dataset = { id: 'published', label: 'Published artifacts', bundleGeneratedAt: scores.provenance.bundle.generated_at };
  const file: Fetched<ScoresFile> = { status: 'ready', value: scores };

  it('is loaded when the index, the bundle and the file agree', () => {
    const state = resolveScoresState(ready, dataset, file);
    expect(state.status).toBe('ready');
    expect(state.status === 'ready' && state.scores).toBe(scores);
    expect(state.status === 'ready' && state.entry).toBe(index.datasets[0]);
    expect(scoresEntry(ready, 'fix-replay')!.kind).toBe('rescored');
    // The real index belongs to the bundles on disk.
    for (const entry of index.datasets) expect(entry.bundle_generated_at).toBe(loadBundle(entry.id).provenance.generated_at);
  });

  it('is loading until both the index and the file have arrived', () => {
    expect(resolveScoresState({ status: 'loading' }, dataset, null).status).toBe('loading');
    expect(resolveScoresState(ready, dataset, null).status).toBe('loading');
    expect(resolveScoresState(ready, dataset, { status: 'loading' }).status).toBe('loading');
  });

  it('says "none" when nothing was exported for the dataset', () => {
    const noIndex = resolveScoresState({ status: 'absent' }, dataset, null);
    expect(noIndex).toEqual({
      status: 'none',
      message: 'No scores have been exported (data/scores-index.json does not exist). Run "npm run rescore" after "npm run export".',
    });
    const unlisted = resolveScoresState(ready, { ...dataset, id: 'other', label: 'Other' }, null);
    expect(unlisted.status).toBe('none');
    expect(unlisted.status === 'none' && unlisted.message).toContain('"Other": data/scores-index.json does not list it');
    expect(scoresEntry(ready, 'other')).toBeNull();
    expect(scoresEntry({ status: 'absent' }, 'published')).toBeNull();
  });

  it('says "invalid", with the reason, for everything that was exported and cannot be used', () => {
    const message = (state: ReturnType<typeof resolveScoresState>) => (state.status === 'invalid' ? state.message : `(${state.status})`);
    // The validator's own message is passed on.
    const broken = structuredClone(scores);
    (broken.rows[3] as { f1_top1: number }).f1_top1 = 1.5;
    let validatorMessage = '';
    try {
      validateScoresFile(broken, 'data/published.scores.json');
    } catch (err) {
      validatorMessage = (err as Error).message;
    }
    expect(validatorMessage).toBe('data/published.scores.json.rows[3].f1_top1: expected a number between 0 and 1, got 1.5');
    expect(message(resolveScoresState(ready, dataset, { status: 'invalid', message: validatorMessage }))).toBe(validatorMessage);
    expect(message(resolveScoresState({ status: 'invalid', message: 'data/scores-index.json.datasets: expected an array, got 1' }, dataset, null))).toBe(
      'data/scores-index.json.datasets: expected an array, got 1',
    );
    // Scores made from another export of the bundle are stale; the file is not even asked for.
    expect(message(resolveScoresState(ready, { ...dataset, bundleGeneratedAt: '2026-01-01T00:00:00.000Z' }, null))).toContain(
      'The scores were made from another export of this dataset',
    );
    expect(message(resolveScoresState(ready, dataset, { status: 'absent' }))).toContain(
      'data/published.scores.json is listed in data/scores-index.json but does not exist',
    );
    // A file that is valid on its own but is not the one the index describes.
    expect(message(resolveScoresState(ready, dataset, { status: 'ready', value: loadScores('fix-replay') }))).toContain(
      'is not the file data/scores-index.json describes',
    );
  });
});
