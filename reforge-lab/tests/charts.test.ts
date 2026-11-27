/**
 * The chart selectors on the real bundles, with the numbers measured on them.
 *
 * Reference values these were compared with (none was used to tune anything):
 *   funnel, published      652 → 652 → 577 → 537 → 534 → 495 …; final 197 / 121 / 92 / 85
 *   overlap < 0.7          0.0 / 8.3 / 14.2 / 16.3 % (PIPELINE_opt_induced_uncertainty, plot 2)
 *   candidate ambiguity    n = 226 / 168 / 155 / 153, 565 of 702 unique (PIPELINE_candidate_ambiguity, plot 1b)
 *   GOLD rows              197 / 121 / 92 / 85 (PIPELINE_decompiler_quality)
 *   transitions, published exits 55 / 22 / 6, no entries, 76 / 89 / 97 % stay in tier (REVIEW.md, B5, correct keys)
 *   transitions, replay    47 / 13 / 2 dropped, 215 → 153 (FIX_BRANCH_STATUS.md)
 */
import { describe, expect, it } from 'vitest';
import { LEVELS } from '../src/core/bundle.ts';
import type { Bundle, JoinedRow, Level, Tier } from '../src/core/bundle.ts';
import {
  TIER_STATES,
  VERDICTS,
  alignmentPoints,
  alignmentScatter,
  candidateAmbiguity,
  confidenceFunnel,
  countAtOrBelow,
  countBelow,
  ecdf,
  majorityTier,
  overlapEcdfs,
  sharesBelow,
  tierMetricEcdfs,
  tierTrajectories,
} from '../src/core/charts.ts';
import type { Tally } from '../src/core/charts.ts';
import { publishedParams } from '../src/core/gates.ts';
import type { GateId, GateParams } from '../src/core/gates.ts';
import { evaluateBundle, storedTiers } from '../src/core/stats.ts';
import { computeGateView, initGateView } from '../src/state/gateView.ts';
import { loadBundle } from './helpers.ts';

/** A tally as `O0/O1/O2/O3/all`, so that an expectation reads like the table it came from. */
const t = (tally: Tally) => [...LEVELS, 'all' as const].map((k) => tally[k]).join('/');

function defaultsOf(bundle: Bundle): GateParams {
  return publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });
}

function without(params: GateParams, ...ids: GateId[]): GateParams {
  const enabled = { ...params.enabled };
  for (const id of ids) enabled[id] = false;
  return { ...params, enabled };
}

function funnelOf(bundle: Bundle, params: GateParams) {
  return confidenceFunnel(bundle.functions, evaluateBundle(bundle, params), params.enabled);
}

// ── Pure pieces ─────────────────────────────────────────────────────────────

describe('ecdf', () => {
  it('counts ties once and keeps cumulative counts', () => {
    const e = ecdf([0.5, 1, 0.5, 0.25, 1, 1]);
    expect(e).toEqual({ n: 6, xs: [0.25, 0.5, 1], cum: [1, 3, 6] });
  });

  it('separates "below" from "at or below"', () => {
    const e = ecdf([0.25, 0.5, 0.5, 1]);
    expect(countBelow(e, 0.5)).toBe(1);
    expect(countAtOrBelow(e, 0.5)).toBe(3);
    expect(countBelow(e, 0)).toBe(0);
    expect(countBelow(e, 2)).toBe(4);
    expect(countAtOrBelow(e, 0.1)).toBe(0);
  });

  it('handles no values and refuses values that are not numbers', () => {
    expect(ecdf([])).toEqual({ n: 0, xs: [], cum: [] });
    expect(() => ecdf([1, Number.NaN])).toThrow(/not a finite number/);
  });
});

describe('majorityTier', () => {
  it('takes the most frequent tier and, on equal counts, the higher one', () => {
    expect(majorityTier([])).toBe('absent');
    expect(majorityTier([''])).toBe('absent');
    expect(majorityTier(['SILVER', 'SILVER', 'GOLD'])).toBe('SILVER');
    expect(majorityTier(['BRONZE', 'GOLD'])).toBe('GOLD');
    expect(majorityTier(['BRONZE', 'SILVER', '', ''])).toBe('SILVER');
  });
});

describe('tierTrajectories on hand-built rows', () => {
  const row = (name: string | null, opt: Level, n = 0): JoinedRow =>
    ({
      test_case: 'p',
      opt,
      key: `p|${opt}|${name ?? 'anon'}${n}`,
      stable_key: name === null ? null : `p|f.c|1|1|${name}`,
      dwarf_function_name: name,
    }) as JoinedRow;

  it('follows keys, leaves nameless rows out and counts them', () => {
    const rows = [
      row('a', 'O0'), row('a', 'O1'), row('a', 'O2'), // GOLD → SILVER → (row, no tier) → no row
      row('h', 'O0', 1), row('h', 'O0', 2), row('h', 'O0', 3), // header copies: SILVER, SILVER, GOLD
      row('late', 'O2'), // enters at O2
      row('never', 'O0'), // never tiered: not a function of this table
      row(null, 'O3'), row(null, 'O3', 1),
    ];
    const tiers: Tier[] = ['GOLD', 'SILVER', '', 'SILVER', 'SILVER', 'GOLD', 'BRONZE', '', 'BRONZE', ''];
    const out = tierTrajectories(rows, tiers);
    expect(out.functions.map((f) => [f.name, f.states.join('>')])).toEqual([
      ['a', 'GOLD>SILVER>absent>absent'],
      ['h', 'SILVER>absent>absent>absent'],
      ['late', 'absent>absent>BRONZE>absent'],
    ]);
    expect(t(out.tiered)).toBe('2/1/1/0/3');
    expect([out.multiRowKeys, out.mixedTierKeys, out.namelessRows, t(out.namelessTiered)]).toEqual([1, 1, 2, '0/0/0/1/1']);
    const [s01, s12, s23] = out.steps;
    expect([s01!.exits, s01!.exitsWithRow, s01!.entries, s01!.tieredBoth, s01!.sameTier]).toEqual([1, 0, 0, 1, 0]);
    expect([s12!.exits, s12!.exitsWithRow, s12!.entries]).toEqual([1, 1, 1]);
    expect([s23!.exits, s23!.exitsWithRow, s23!.entries, s23!.counts.absent.absent]).toEqual([1, 0, 0, 2]);
    expect(out.signatures.map((s) => [s.id, s.count])).toEqual([
      ['GOLD>SILVER>absent>absent', 1],
      ['SILVER>absent>absent>absent', 1],
      ['absent>absent>BRONZE>absent', 1],
    ]);
  });
});

// ── The real bundles ────────────────────────────────────────────────────────

interface Expected {
  /** Remaining rows per stage at the dataset's own parameters, `O0/O1/O2/O3/all`. */
  funnel: string[];
  funnelLost: (string | null)[];
  /** Gate 5 switched off: remaining at and after gate 5, and what it would have stopped. */
  gate5Off: { remaining: string; skipped: string };
  /** Gates 2 and 3 switched off: remaining after gate 4 and at the end. */
  gates23Off: { skipped2: string; skipped3: string; afterGate4: string; final: string };
  goldByLevel: number[];
  trajectories: {
    tiered: string;
    namelessRows: number;
    namelessTiered: string;
    steps: { exits: number; exitsWithRow: number; sameTier: number; tieredBoth: number; matrix: number[][] }[];
    signatures: [string, number][];
  };
  placeholderZero: number[];
  insnAtMostOne: number[];
}

const EXPECTED: Record<string, Expected> = {
  published: {
    funnel: [
      '226/163/134/129/652',
      '226/163/134/129/652',
      '197/153/116/111/577',
      '197/141/103/96/537',
      '197/140/102/95/534',
      '197/121/92/85/495',
      '197/121/92/85/495',
      '197/121/92/85/495',
      '197/121/92/85/495',
    ],
    funnelLost: [null, '0/0/0/0/0', '29/10/18/18/75', '0/12/13/15/40', '0/1/1/1/3', '0/19/10/10/39', '0/0/0/0/0', '0/0/0/0/0', '0/0/0/0/0'],
    gate5Off: { remaining: '197/140/102/95/534', skipped: '0/19/10/10/39' },
    gates23Off: { skipped2: '29/10/18/18/75', skipped3: '29/22/31/33/115', afterGate4: '226/142/104/97/569', final: '226/123/94/87/530' },
    goldByLevel: [197, 121, 92, 85],
    trajectories: {
      tiered: '215/160/138/132/215',
      namelessRows: 39,
      namelessTiered: '0/1/16/20/37',
      steps: [
        { exits: 55, exitsWithRow: 53, sameTier: 121, tieredBoth: 160, matrix: [[121, 23, 16, 37], [0, 0, 0, 18], [0, 0, 0, 0], [0, 0, 0, 0]] },
        { exits: 22, exitsWithRow: 22, sameTier: 123, tieredBoth: 138, matrix: [[92, 13, 1, 15], [0, 19, 1, 3], [0, 0, 12, 4], [0, 0, 0, 55]] },
        { exits: 6, exitsWithRow: 6, sameTier: 128, tieredBoth: 132, matrix: [[85, 4, 0, 3], [0, 30, 0, 2], [0, 0, 13, 1], [0, 0, 0, 77]] },
      ],
      signatures: [
        ['GOLD>GOLD>GOLD>GOLD', 85],
        ['GOLD>absent>absent>absent', 37],
        ['GOLD>SILVER>SILVER>SILVER', 19],
        ['SILVER>absent>absent>absent', 18],
        ['GOLD>GOLD>absent>absent', 15],
        ['GOLD>GOLD>SILVER>SILVER', 11],
        ['GOLD>BRONZE>BRONZE>BRONZE', 11],
        ['GOLD>GOLD>GOLD>SILVER', 4],
        ['GOLD>BRONZE>absent>absent', 4],
        ['GOLD>GOLD>GOLD>absent', 3],
        ['GOLD>SILVER>absent>absent', 3],
        ['GOLD>GOLD>SILVER>absent', 2],
        ['GOLD>GOLD>BRONZE>BRONZE', 1],
        ['GOLD>SILVER>BRONZE>BRONZE', 1],
        ['GOLD>BRONZE>BRONZE>absent', 1],
      ],
    },
    placeholderZero: [86, 73, 56, 48],
    insnAtMostOne: [2, 31, 32, 29],
  },
  'fix-replay': {
    funnel: [
      '226/164/151/148/689',
      '226/164/151/148/689',
      '197/154/133/128/612',
      '197/142/116/110/565',
      '197/141/115/109/562',
      '197/141/114/108/560',
      '197/141/114/108/560',
      '197/141/114/108/560',
      '197/141/114/108/560',
    ],
    funnelLost: [null, '0/0/0/0/0', '29/10/18/20/77', '0/12/17/18/47', '0/1/1/1/3', '0/0/1/1/2', '0/0/0/0/0', '0/0/0/0/0', '0/0/0/0/0'],
    gate5Off: { remaining: '197/141/115/109/562', skipped: '0/0/1/1/2' },
    gates23Off: { skipped2: '29/10/18/20/77', skipped3: '29/22/35/38/124', afterGate4: '226/143/118/112/599', final: '226/143/117/111/597' },
    goldByLevel: [197, 141, 114, 108],
    trajectories: {
      tiered: '215/168/155/153/215',
      namelessRows: 0,
      namelessTiered: '0/0/0/0/0',
      steps: [
        { exits: 47, exitsWithRow: 45, sameTier: 141, tieredBoth: 168, matrix: [[141, 23, 4, 29], [0, 0, 0, 18], [0, 0, 0, 0], [0, 0, 0, 0]] },
        { exits: 13, exitsWithRow: 13, sameTier: 139, tieredBoth: 155, matrix: [[114, 13, 1, 13], [0, 22, 1, 0], [0, 1, 3, 0], [0, 0, 0, 47]] },
        { exits: 2, exitsWithRow: 2, sameTier: 147, tieredBoth: 153, matrix: [[108, 5, 0, 1], [0, 34, 1, 1], [0, 0, 5, 0], [0, 0, 0, 60]] },
      ],
      signatures: [
        ['GOLD>GOLD>GOLD>GOLD', 108],
        ['GOLD>absent>absent>absent', 29],
        ['GOLD>SILVER>SILVER>SILVER', 22],
        ['SILVER>absent>absent>absent', 18],
        ['GOLD>GOLD>absent>absent', 13],
        ['GOLD>GOLD>SILVER>SILVER', 12],
        ['GOLD>GOLD>GOLD>SILVER', 5],
        ['GOLD>BRONZE>BRONZE>BRONZE', 3],
        ['GOLD>GOLD>GOLD>absent', 1],
        ['GOLD>GOLD>SILVER>absent', 1],
        ['GOLD>GOLD>BRONZE>BRONZE', 1],
        ['GOLD>SILVER>BRONZE>BRONZE', 1],
        ['GOLD>BRONZE>SILVER>BRONZE', 1],
      ],
    },
    placeholderZero: [86, 93, 76, 68],
    insnAtMostOne: [2, 51, 46, 43],
  },
};

describe.each(Object.keys(EXPECTED))('chart selectors on %s', (id) => {
  const bundle = loadBundle(id);
  const rows = bundle.functions;
  const defaults = defaultsOf(bundle);
  const baseline = evaluateBundle(bundle, defaults);
  const want = EXPECTED[id]!;

  describe('confidence funnel', () => {
    it('counts what is left after each gate, and what each gate removed', () => {
      const funnel = funnelOf(bundle, defaults);
      expect(funnel.stages.map((s) => s.id)).toEqual([
        'ELIGIBLE', 'ORACLE_NOT_ACCEPT', 'ALIGN_NOT_MATCH', 'ALIGN_NOT_UNIQUE', 'ALIGN_RATIO_LOW',
        'NOT_JOINED_STRONG', 'IS_NOISE_FUNCTION', 'CFG_LOW', 'FATAL_WARNING',
      ]);
      expect(funnel.stages.map((s) => t(s.remaining))).toEqual(want.funnel);
      expect(funnel.stages.map((s) => (s.lost ? t(s.lost) : null))).toEqual(want.funnelLost);
      expect(funnel.stages.every((s) => s.enabled && s.skipped === null)).toBe(true);
    });

    it('ends at the high-confidence rows: the GOLD rows and the logged reject reasons', () => {
      const funnel = funnelOf(bundle, defaults);
      const last = funnel.stages.at(-1)!;
      expect(funnel.gold).toEqual(last.remaining);
      expect(LEVELS.map((l) => last.remaining[l])).toEqual(want.goldByLevel);
      // Independent of the selector: stored GOLD rows, and the stored first failing gate of eligible rows.
      expect(LEVELS.map((l) => rows.filter((r) => r.opt === l && r.confidence_tier === 'GOLD').length)).toEqual(want.goldByLevel);
      for (const stage of funnel.stages.slice(1)) {
        expect(stage.lost!.all).toBe(rows.filter((r) => r.eligible_for_gold && r.hc_reject_reason === stage.id).length);
      }
    });

    it('reports a switched-off gate as off, with what it would have stopped, not as losing nothing', () => {
      const funnel = funnelOf(bundle, without(defaults, 'NOT_JOINED_STRONG'));
      const gate5 = funnel.stages.find((s) => s.id === 'NOT_JOINED_STRONG')!;
      expect(gate5.enabled).toBe(false);
      expect(gate5.lost).toBeNull();
      expect(t(gate5.skipped!)).toBe(want.gate5Off.skipped);
      expect(t(gate5.remaining)).toBe(want.gate5Off.remaining);
      expect(t(funnel.stages.at(-1)!.remaining)).toBe(want.gate5Off.remaining);
      // Every gate before it is untouched.
      expect(funnel.stages.slice(0, 5).map((s) => t(s.remaining))).toEqual(want.funnel.slice(0, 5));
    });

    it('lets rows through two switched-off gates and stops them at the next enabled one', () => {
      const funnel = funnelOf(bundle, without(defaults, 'ALIGN_NOT_MATCH', 'ALIGN_NOT_UNIQUE'));
      const [, , g2, g3, g4] = funnel.stages;
      expect([g2!.lost, g3!.lost]).toEqual([null, null]);
      expect(t(g2!.skipped!)).toBe(want.gates23Off.skipped2);
      expect(t(g3!.skipped!)).toBe(want.gates23Off.skipped3);
      expect(t(g2!.remaining)).toBe(want.funnel[0]);
      expect(t(g4!.remaining)).toBe(want.gates23Off.afterGate4);
      expect(t(funnel.stages.at(-1)!.remaining)).toBe(want.gates23Off.final);
    });

    it('agrees with the gate view at any setting: the end of the funnel is the yield numerator', () => {
      for (const params of [defaults, without(defaults, 'NOT_JOINED_STRONG'), { ...defaults, alignMatchThreshold: 0.9 }]) {
        const model = computeGateView(bundle, { ...initGateView(defaults), params }, baseline);
        const funnel = confidenceFunnel(rows, model.current, params.enabled);
        expect(LEVELS.map((l) => funnel.gold[l])).toEqual(model.currentYield.map((y) => y.gold));
        expect(LEVELS.map((l) => funnel.stages[0]!.remaining[l])).toEqual(model.currentYield.map((y) => y.eligible));
      }
    });
  });

  // The alignment of the replay holds the same 702 pairs with the same ratios, gaps and candidates as the
  // published one (measured, not assumed): charts 2, 3 and 5 therefore show the same numbers on both.
  describe('alignment decision space', () => {
    const points = alignmentPoints(bundle);

    it('has one point per alignment pair', () => {
      expect(points).toHaveLength(702);
      expect(LEVELS.map((l) => points.filter((p) => p.level === l).length)).toEqual([226, 168, 155, 153]);
      expect(points).toHaveLength(Object.values(bundle.alignment).filter((e) => e.kind === 'pair').length);
      for (const p of points) {
        expect(p.gap).toBe(rows[p.index]!.align_gap_count);
        expect(p.ratio).toBe(rows[p.index]!.align_overlap_ratio);
      }
    });

    it('counts the pairs at gap 0 and ratio 1.0 instead of marking them', () => {
      const s = alignmentScatter(points, baseline, baseline);
      expect([s.marks.length, s.perfectTotal, s.changed]).toEqual([111, 591, 0]);
      expect(VERDICTS.map((v) => t(s.perfect[v]))).toEqual(['197/141/115/109/562', '29/0/0/0/29', '0/0/0/0/0']);
      expect(VERDICTS.map((v) => t(s.verdicts[v]))).toEqual(['197/154/133/128/612', '29/0/1/2/32', '0/14/21/23/58']);
      expect(s.baselineVerdicts).toEqual(s.verdicts);
      expect(s.marks.every((m) => !(m.gap === 0 && m.ratio === 1))).toBe(true);
      // The recomputed verdict at the dataset's own parameters is the stored one.
      for (const m of s.marks) expect(m.verdict).toBe(rows[m.index]!.align_verdict);
    });

    it('numbers the marks that share one position', () => {
      const s = alignmentScatter(points, baseline, baseline);
      const cells = new Map<string, number[]>();
      for (const m of s.marks) {
        const id = `${m.gap}|${m.ratio}`;
        cells.set(id, [...(cells.get(id) ?? []), m.slot]);
        expect(m.slots).toBe(s.marks.filter((o) => o.gap === m.gap && o.ratio === m.ratio).length);
      }
      expect(cells.size).toBe(84);
      expect(Math.max(...s.marks.map((m) => m.slots))).toBe(4);
      for (const slots of cells.values()) expect(slots).toEqual(slots.map((_, i) => i));
    });

    it('recomputes the verdicts when the MATCH threshold moves', () => {
      const up = alignmentScatter(points, evaluateBundle(bundle, { ...defaults, alignMatchThreshold: 0.9 }), baseline);
      expect(up.changed).toBe(40);
      expect(VERDICTS.map((v) => t(up.verdicts[v]))).toEqual(['197/143/118/114/572', '29/0/1/2/32', '0/25/36/37/98']);
      expect(up.marks.filter((m) => m.verdict !== m.baselineVerdict)).toHaveLength(40);
      expect(up.perfectTotal).toBe(591);

      const down = alignmentScatter(points, evaluateBundle(bundle, { ...defaults, alignMatchThreshold: 0.5 }), baseline);
      expect(down.changed).toBe(37);
      expect(VERDICTS.map((v) => t(down.verdicts[v]))).toEqual(['197/162/146/143/648', '29/0/2/2/33', '0/6/7/8/21']);
      expect(down.baselineVerdicts).toEqual(up.baselineVerdicts);
    });
  });

  describe('ECDF of overlap ratio', () => {
    const ecdfs = overlapEcdfs(alignmentPoints(bundle));

    it('gives the share of pairs below the threshold per level', () => {
      const at07 = sharesBelow(ecdfs, 0.7);
      expect(at07.map((s) => `${s.below}/${s.n}`)).toEqual(['0/226', '14/168', '22/155', '25/153']);
      expect(at07.map((s) => (s.share! * 100).toFixed(1))).toEqual(['0.0', '8.3', '14.2', '16.3']);
      expect(sharesBelow(ecdfs, 0.9).map((s) => s.below)).toEqual([0, 25, 37, 39]);
      expect(sharesBelow(ecdfs, 0.5).map((s) => s.below)).toEqual([0, 6, 7, 9]);
      expect(sharesBelow(ecdfs, 1).map((s) => s.below)).toEqual([0, 27, 40, 44]);
    });

    it('is a distribution function: ascending values, counts ending at n', () => {
      for (const level of LEVELS) {
        const e = ecdfs[level];
        expect(e.cum.at(-1)).toBe(e.n);
        expect(e.xs.at(-1)).toBe(1);
        expect([...e.xs].sort((a, b) => a - b)).toEqual(e.xs);
        expect(new Set(e.xs).size).toBe(e.xs.length);
      }
      expect(ecdfs.O0.xs).toEqual([1]);
      expect([ecdfs.O1.xs.length, ecdfs.O1.xs[0], ecdfs.O1.cum.at(-2)]).toEqual([26, 0.239521, 27]);
    });
  });

  describe('tier trajectories', () => {
    const out = tierTrajectories(rows, storedTiers(rows));

    it('follows 215 functions and says what the counting rule had to decide', () => {
      expect(out.functions).toHaveLength(215);
      expect(t(out.tiered)).toBe(want.trajectories.tiered);
      expect(out.multiRowKeys).toBe(10);
      expect(out.mixedTierKeys).toBe(0);
      expect(out.namelessRows).toBe(want.trajectories.namelessRows);
      expect(t(out.namelessTiered)).toBe(want.trajectories.namelessTiered);
      expect(new Set(out.functions.map((f) => f.stableKey)).size).toBe(215);
    });

    it('counts every tiered row once: functions, extra header copies and nameless rows add up', () => {
      const extraCopies = new Map<string, number>();
      for (const r of rows) {
        if (r.confidence_tier === '' || r.stable_key === null) continue;
        const cell = `${r.stable_key}|${r.opt}`;
        extraCopies.set(cell, (extraCopies.get(cell) ?? -1) + 1);
      }
      const extra = [...extraCopies.values()].reduce((a, b) => a + b, 0);
      expect(extra).toBe(11);
      expect(out.tiered.O0 + out.tiered.O1 + out.tiered.O2 + out.tiered.O3 + extra + out.namelessTiered.all).toBe(
        rows.filter((r) => r.confidence_tier !== '').length,
      );
    });

    it('gives the three transition matrices', () => {
      expect(out.steps.map((s) => `${s.from}>${s.to}`)).toEqual(['O0>O1', 'O1>O2', 'O2>O3']);
      out.steps.forEach((step, i) => {
        const w = want.trajectories.steps[i]!;
        expect(TIER_STATES.map((a) => TIER_STATES.map((b) => step.counts[a][b]))).toEqual(w.matrix);
        expect([step.exits, step.exitsWithRow, step.entries, step.sameTier, step.tieredBoth]).toEqual([
          w.exits, w.exitsWithRow, 0, w.sameTier, w.tieredBoth,
        ]);
        expect(w.matrix.flat().reduce((a, b) => a + b, 0)).toBe(215);
      });
    });

    it('ranks the trajectory signatures', () => {
      expect(out.signatures.map((s) => [s.id, s.count])).toEqual(want.trajectories.signatures);
      expect(out.signatures.reduce((n, s) => n + s.count, 0)).toBe(215);
      for (const sig of out.signatures) {
        expect(out.functions.filter((f) => f.states.join('>') === sig.id)).toHaveLength(sig.count);
      }
    });
  });

  describe('candidate ambiguity', () => {
    it('splits the pairs into one candidate, header replication, other', () => {
      expect(candidateAmbiguity(bundle).map((a) => [a.level, a.pairs, a.unique, a.header, a.other, a.none])).toEqual([
        ['O0', 226, 197, 29, 0, 0],
        ['O1', 168, 142, 0, 26, 0],
        ['O2', 155, 116, 1, 38, 0],
        ['O3', 153, 110, 2, 41, 0],
        ['all', 702, 565, 32, 105, 0],
      ]);
    });

    it('uses a candidate count and reasons that agree with the joined rows', () => {
      for (const row of rows) {
        const entry = bundle.alignment[row.key]!;
        if (entry.kind !== 'pair') continue;
        expect(entry.candidates.length).toBe(row.align_n_candidates);
        expect([...entry.reasons].sort()).toEqual([...row.align_reason_tags].sort());
      }
    });
  });

  describe('decompiler output on GOLD functions', () => {
    const tiers = storedTiers(rows);

    it('takes the stored GOLD rows per level', () => {
      const rate = tierMetricEcdfs(rows, tiers, 'GOLD', 'placeholder_type_rate');
      const ratio = tierMetricEcdfs(rows, tiers, 'GOLD', 'insn_to_c_ratio');
      expect(LEVELS.map((l) => rate[l].n)).toEqual(want.goldByLevel);
      expect(LEVELS.map((l) => ratio[l].n)).toEqual(want.goldByLevel);
      expect(LEVELS.map((l) => countAtOrBelow(rate[l], 0))).toEqual(want.placeholderZero);
      expect(LEVELS.map((l) => countAtOrBelow(ratio[l], 1))).toEqual(want.insnAtMostOne);
      for (const l of LEVELS) {
        expect([rate[l].xs[0], rate[l].xs.at(-1)]).toEqual([0, 1]);
        expect(ratio[l].xs[0]).toBeGreaterThan(0);
      }
      expect([ratio.O0.xs[0], ratio.O0.xs.at(-1)]).toEqual([0.8519, 4.9231]);
    });
  });
});
