import { describe, expect, it } from 'vitest';
import { evaluateRow, publishedParams } from '../src/core/gates.ts';
import type { GateParams } from '../src/core/gates.ts';
import { evaluateBundle, strongJoinSizes, thresholdMargin } from '../src/core/stats.ts';
import type { RatioThresholdKey } from '../src/core/stats.ts';
import {
  draftAfterInput,
  formatBound,
  formatMargin,
  formatStrongJoinSizes,
  overlapOrderNote,
  resolveTransitionFilter,
  thresholdFieldView,
  transitionGroupId,
} from '../src/state/gateView.ts';
import { datasetNotice, functionNotice } from '../src/state/routeNotice.ts';
import { loadBundle } from './helpers.ts';

const justAbove = (v: number) => v + Math.max(Math.abs(v) * 4 * Number.EPSILON, Number.MIN_VALUE);

function changedRows(id: 'published' | 'fix-replay', params: GateParams, key: RatioThresholdKey, t: number): number {
  const bundle = loadBundle(id);
  const base = evaluateBundle(bundle, params);
  const moved = evaluateBundle(bundle, { ...params, [key]: t });
  return base.filter((r, i) => r.tier !== moved[i]!.tier).length;
}

describe.each(['published', 'fix-replay'] as const)('thresholdMargin on %s', (id) => {
  const bundle = loadBundle(id);
  const params = publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });

  it.each(['alignRatioMin', 'strongOverlap'] as const)('%s agrees with re-evaluating the bundle', (key) => {
    const m = thresholdMargin(bundle, params, key);
    const c = params[key];
    if (m.below !== null) {
      expect(changedRows(id, params, key, m.below.at)).toBe(m.below.rows); // at the end: flips
      expect(changedRows(id, params, key, justAbove(m.below.at))).toBe(0); // just inside: none
    } else {
      expect(changedRows(id, params, key, 0)).toBe(0);
    }
    if (m.above !== null) {
      expect(changedRows(id, params, key, m.above.at)).toBe(0); // at the end: still none
      expect(changedRows(id, params, key, justAbove(m.above.at))).toBe(m.above.rows);
    } else {
      expect(changedRows(id, params, key, 1)).toBe(0);
    }
    // a sample of values inside the interval
    const lo = m.below?.at ?? 0;
    const hi = m.above?.at ?? 1;
    for (const f of [0.1, 0.5, 0.9]) {
      const t = lo + (hi - lo) * f;
      if (t > lo && t <= hi) expect(changedRows(id, params, key, t)).toBe(0);
    }
    expect(c).toBeGreaterThan(lo);
    expect(c).toBeLessThanOrEqual(hi);
  });

  it('is correct from a modified starting point too', () => {
    // Starting below print_divider's ratio: the same three rows are now the upper end.
    const start = { ...params, alignRatioMin: 0.7 };
    const m = thresholdMargin(bundle, start, 'alignRatioMin');
    expect(m.above).toEqual({ at: 0.757576, rows: 3 });
    expect(changedRows(id, start, 'alignRatioMin', justAbove(m.above!.at))).toBe(3);
    expect(changedRows(id, start, 'alignRatioMin', m.above!.at)).toBe(0);
    // Measured: below 0.7 nothing else is decided by this gate, all the way down to 0.
    expect(m.below).toBeNull();
    expect(changedRows(id, start, 'alignRatioMin', 0)).toBe(0);
  });
});

describe('margins at published settings, exact values', () => {
  const margin = (id: 'published' | 'fix-replay', key: RatioThresholdKey) => {
    const bundle = loadBundle(id);
    return thresholdMargin(bundle, publishedParams({ tierRequiresName: bundle.policy.tier_requires_name }), key);
  };

  it('gate 4 is inert from print_divider\'s ratio up to 1, on both datasets', () => {
    for (const id of ['published', 'fix-replay'] as const) {
      const m = margin(id, 'alignRatioMin');
      expect(m.below).toEqual({ at: 0.757576, rows: 3 });
      expect(m.above).toBeNull();
      expect(formatMargin(m)).toBe('No tier change in (0.757576, 1] · lower: 3 rows change · higher: no change');
    }
  });

  it('gate 5 on the published data sits between 7/8 and 10/11: the byte lost per function', () => {
    const m = margin('published', 'strongOverlap');
    expect(m.below).toEqual({ at: 7 / 8, rows: 21 });
    expect(m.above).toEqual({ at: 10 / 11, rows: 7 });
    // 10/11 = 0.909090…: the upper end is rounded down, so the printed interval stays inside the true one.
    expect(formatMargin(m)).toBe('No tier change in (0.875, 0.90909] · lower: 21 rows change · higher: 7 rows change');
  });

  it('gate 5 on the replay only binds on the one partial overlap', () => {
    const m = margin('fix-replay', 'strongOverlap');
    expect(m.below?.rows).toBe(1);
    expect(m.below!.at).toBeGreaterThan(0.66);
    expect(m.below!.at).toBeLessThan(0.67);
    expect(m.above).toBeNull();
  });
});

describe('formatMargin', () => {
  it('rounds bounds inward and never prints an interval wider than the true one', () => {
    expect(formatBound(10 / 11, 'upper')).toBe('0.90909');
    expect(formatBound(10 / 11, 'lower')).toBe('0.909091');
    expect(formatBound(0.875, 'upper')).toBe('0.875');
    expect(formatBound(0.875, 'lower')).toBe('0.875');
    expect(Number(formatBound(2 / 3, 'upper'))).toBeLessThanOrEqual(2 / 3);
    expect(Number(formatBound(2 / 3, 'lower'))).toBeGreaterThanOrEqual(2 / 3);
  });

  it('covers every combination of open and closed ends', () => {
    const base = { key: 'alignRatioMin' as const, value: 0.5 };
    expect(formatMargin({ ...base, below: null, above: null })).toBe('No tier change in [0, 1] · lower: no change · higher: no change');
    expect(formatMargin({ ...base, below: { at: 0.25, rows: 1 }, above: null })).toBe('No tier change in (0.25, 1] · lower: 1 row change · higher: no change');
    expect(formatMargin({ ...base, below: null, above: { at: 0.75, rows: 2 } })).toBe('No tier change in [0, 0.75] · lower: no change · higher: 2 rows change');
  });
});

describe('strongJoinSizes', () => {
  it.each(['published', 'fix-replay'] as const)('matches a direct count on %s', (id) => {
    const bundle = loadBundle(id);
    const params = publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });
    const results = evaluateBundle(bundle, params);
    const s = strongJoinSizes(bundle.functions, results, 'eligible');
    const alone = bundle.functions.filter((r, i) => r.eligible_for_gold && results[i]!.failing.join() === 'NOT_JOINED_STRONG');
    const passing = bundle.functions.filter((r, i) => r.eligible_for_gold && results[i]!.pass.NOT_JOINED_STRONG);
    expect(s.alone).toBe(alone.length);
    expect(s.aloneMinBytes).toBe(Math.min(...alone.map((r) => r.dwarf_total_range_bytes)));
    expect(s.aloneMaxBytes).toBe(Math.max(...alone.map((r) => r.dwarf_total_range_bytes)));
    expect(s.passing).toBe(passing.length);
    expect(s.passingMinBytes).toBe(Math.min(...passing.map((r) => r.dwarf_total_range_bytes)));
    // consistent with the matrix 'alone' definition and with evaluateRow
    expect(results.length).toBe(bundle.functions.length);
    expect(evaluateRow(alone[0]!, null, params).failing).toEqual(['NOT_JOINED_STRONG']);
  });
  it('formats an empty and a filled result', () => {
    const none = { alone: 0, aloneMinBytes: null, aloneMaxBytes: null, passing: 0, passingMinBytes: null, aloneShorterThanPassing: 0 };
    expect(formatStrongJoinSizes(none)).toBe('Gate 5 decides no row alone');
    expect(
      formatStrongJoinSizes({ alone: 1, aloneMinBytes: 4, aloneMaxBytes: 4, passing: 9, passingMinBytes: 10, aloneShorterThanPassing: 1 }),
    ).toBe('Gate 5 alone: 1 row, 4–4 bytes · 1 of 1 shorter than the smallest passing function (10 bytes)');
  });

  it('shows the strong-join gate as a size filter on the published data and not on the replay', () => {
    const sizes = (id: 'published' | 'fix-replay') => {
      const bundle = loadBundle(id);
      const params = publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });
      return strongJoinSizes(bundle.functions, evaluateBundle(bundle, params), 'eligible');
    };
    // Published: 39 rows fail gate 5 alone; all but the two partial overlaps of
    // format_int_array are shorter than the smallest function that passes (11 bytes).
    expect(sizes('published')).toMatchObject({ alone: 39, passingMinBytes: 11, aloneShorterThanPassing: 37 });
    // Replay: only format_int_array is left, and one-byte functions pass.
    expect(sizes('fix-replay')).toMatchObject({ alone: 2, passingMinBytes: 1, aloneShorterThanPassing: 0 });
  });
});

describe('threshold field', () => {
  it('shows the value in use when there is no draft', () => {
    expect(thresholdFieldView('strongOverlap', null, 0.9)).toEqual({ text: '0.9', invalid: false, inUse: 0.9 });
  });
  it('marks cleared and non-numeric text invalid and keeps the value in use', () => {
    expect(draftAfterInput('strongOverlap', '')).toBe('');
    expect(thresholdFieldView('strongOverlap', '', 0.9)).toEqual({ text: '', invalid: true, inUse: 0.9 });
    expect(thresholdFieldView('strongOverlap', '-', 0.9).invalid).toBe(true);
  });
  it('keeps typed text that stands for the value, replaces out-of-range text', () => {
    expect(draftAfterInput('strongOverlap', '0.85')).toBe('0.85');
    expect(thresholdFieldView('strongOverlap', '0.85', 0.85).invalid).toBe(false);
    expect(draftAfterInput('strongOverlap', '7')).toBeNull();
    expect(draftAfterInput('maxAlignCandidates', '2.5')).toBeNull();
  });
  it('is invalid when the text and the value differ', () => {
    expect(thresholdFieldView('strongOverlap', '0.85', 0.9).invalid).toBe(true);
  });
});

describe('tier-changes filter', () => {
  const groups = [{ from: 'SILVER', to: 'GOLD' }];
  it('keeps a filter whose group exists', () => {
    expect(resolveTransitionFilter(transitionGroupId('SILVER', 'GOLD'), groups)).toBe('SILVER>GOLD');
  });
  it('resolves to none when the group is gone or there is no filter', () => {
    expect(resolveTransitionFilter('BRONZE>GOLD', groups)).toBeNull();
    expect(resolveTransitionFilter('SILVER>GOLD', [])).toBeNull();
    expect(resolveTransitionFilter(null, groups)).toBeNull();
  });
});

describe('overlap order note', () => {
  it('appears only when weak is above strong', () => {
    expect(overlapOrderNote({ strongOverlap: 0.9, weakOverlap: 0.3 })).toBeNull();
    expect(overlapOrderNote({ strongOverlap: 0.5, weakOverlap: 0.5 })).toBeNull();
    expect(overlapOrderNote({ strongOverlap: 0.4, weakOverlap: 0.6 })).toMatch(/no row can be JOINED_WEAK/);
  });
  it('is true: with weak above strong no row is JOINED_WEAK', () => {
    const bundle = loadBundle('published');
    const params = { ...publishedParams({ tierRequiresName: true }), strongOverlap: 0.4, weakOverlap: 0.6 };
    expect(evaluateBundle(bundle, params).some((r) => r.matchKind === 'JOINED_WEAK')).toBe(false);
  });
});

describe('route notices', () => {
  it('names an unknown dataset, not a known or absent one', () => {
    expect(datasetNotice('nope', ['published'], 'Published')).toMatch(/"nope" does not exist/);
    expect(datasetNotice('published', ['published'], 'Published')).toBeNull();
    expect(datasetNotice(null, ['published'], 'Published')).toBeNull();
  });
  it('names an unknown program or function', () => {
    expect(functionNotice('zz', null, ['a'], ['f'], 'a')).toMatch(/Program "zz"/);
    expect(functionNotice('a', 'g', ['a'], ['f'], 'a')).toMatch(/Function "g"/);
    expect(functionNotice('a', 'f', ['a'], ['f'], 'a')).toBeNull();
    expect(functionNotice(null, null, ['a'], ['f'], 'a')).toBeNull();
  });
});
