/** Unit tests of the gate module on hand-built rows (no bundle needed). */
import { describe, expect, it } from 'vitest';
import {
  GATE_IDS,
  assignTier,
  classifyMatchKind,
  evaluateRow,
  publishedParams,
  recomputeAlignVerdict,
} from '../src/core/gates.ts';
import type { GateInput, GateParams } from '../src/core/gates.ts';

const P = publishedParams({ tierRequiresName: false });

/** A row that passes every gate. */
function goldRow(overrides: Partial<GateInput> = {}): GateInput {
  return {
    dwarf_oracle_verdict: 'ACCEPT',
    align_verdict: 'MATCH',
    align_n_candidates: 1,
    align_overlap_ratio: 1,
    pc_overlap_ratio: 0.99,
    n_near_ties: 0,
    dwarf_total_range_bytes: 100,
    is_external_block: false,
    is_thunk: false,
    is_aux_function: false,
    is_import_proxy: false,
    cfg_completeness: 'HIGH',
    warning_tags: [],
    eligible_for_gold: true,
    dwarf_function_name: 'f',
    ...overrides,
  };
}

function cand(ratio: number, hash = 'h', tu = 'a.i', count = 10) {
  return { overlap_ratio: ratio, overlap_count: count, context_hash: hash, tu_path: tu };
}

describe('classifyMatchKind', () => {
  it('follows verdict.py branch by branch', () => {
    expect(classifyMatchKind(1, 0, false, 0.9, 0.3)).toBe('NO_RANGE');
    expect(classifyMatchKind(0, 0, true, 0.9, 0.3)).toBe('NO_MATCH');
    expect(classifyMatchKind(0.95, 1, true, 0.9, 0.3)).toBe('MULTI_MATCH');
    expect(classifyMatchKind(0.9, 0, true, 0.9, 0.3)).toBe('JOINED_STRONG');
    expect(classifyMatchKind(0.8999, 0, true, 0.9, 0.3)).toBe('JOINED_WEAK');
    expect(classifyMatchKind(0.3, 0, true, 0.9, 0.3)).toBe('JOINED_WEAK');
    expect(classifyMatchKind(0.2999, 0, true, 0.9, 0.3)).toBe('NO_MATCH');
  });

  it('is what turns (N-1)/N into a size filter', () => {
    // 7/8 bytes joined: weak. 10/11: strong.
    expect(classifyMatchKind(7 / 8, 0, true, 0.9, 0.3)).toBe('JOINED_WEAK');
    expect(classifyMatchKind(10 / 11, 0, true, 0.9, 0.3)).toBe('JOINED_STRONG');
  });
});

describe('assignTier', () => {
  it('mirrors _assign_confidence_tier', () => {
    expect(assignTier(true, 'JOINED_STRONG', true, true, false)).toBe('GOLD');
    expect(assignTier(false, 'JOINED_STRONG', true, true, false)).toBe('SILVER');
    expect(assignTier(false, 'JOINED_STRONG', false, true, false)).toBe('BRONZE');
    expect(assignTier(false, 'JOINED_WEAK', true, true, false)).toBe('BRONZE');
    expect(assignTier(false, 'NO_MATCH', true, true, false)).toBe('');
    expect(assignTier(false, 'MULTI_MATCH', true, true, false)).toBe('');
    expect(assignTier(false, 'NO_RANGE', false, true, false)).toBe('');
  });

  it('withholds the tier from nameless functions only under the v1.3 rule', () => {
    expect(assignTier(false, 'JOINED_STRONG', false, false, false)).toBe('BRONZE');
    expect(assignTier(false, 'JOINED_STRONG', false, false, true)).toBe('');
    expect(assignTier(true, 'JOINED_STRONG', true, false, true)).toBe('');
  });
});

describe('evaluateRow', () => {
  it('passes a clean row', () => {
    const res = evaluateRow(goldRow(), null, P);
    expect(res.failing).toEqual([]);
    expect(res.rejectReason).toBeNull();
    expect(res.isHighConfidence).toBe(true);
    expect(res.tier).toBe('GOLD');
  });

  it('logs the first failing gate but reports all of them', () => {
    const res = evaluateRow(
      goldRow({ align_verdict: 'AMBIGUOUS', align_n_candidates: 2, align_overlap_ratio: 0.5 }),
      null,
      P,
    );
    expect(res.rejectReason).toBe('ALIGN_NOT_MATCH');
    expect(res.failing).toEqual(['ALIGN_NOT_MATCH', 'ALIGN_NOT_UNIQUE', 'ALIGN_RATIO_LOW']);
    expect(res.tier).toBe('SILVER');
  });

  it.each([
    ['ORACLE_NOT_ACCEPT', { dwarf_oracle_verdict: 'WARN' }],
    ['ALIGN_NOT_MATCH', { align_verdict: 'NO_MATCH' }],
    ['ALIGN_NOT_UNIQUE', { align_n_candidates: 2 }],
    ['ALIGN_NOT_UNIQUE', { align_n_candidates: null }],
    ['ALIGN_RATIO_LOW', { align_overlap_ratio: 0.949 }],
    ['ALIGN_RATIO_LOW', { align_overlap_ratio: null }],
    ['NOT_JOINED_STRONG', { pc_overlap_ratio: 0.875 }],
    ['IS_NOISE_FUNCTION', { is_thunk: true }],
    ['ALIGN_NOT_UNIQUE', { align_n_candidates: 0 }],
    ['IS_NOISE_FUNCTION', { is_import_proxy: true }],
    ['IS_NOISE_FUNCTION', { is_external_block: true }],
    ['IS_NOISE_FUNCTION', { is_aux_function: true }],
    ['CFG_LOW', { cfg_completeness: 'LOW' }],
    ['FATAL_WARNING', { warning_tags: ['UNRESOLVED_INDIRECT_JUMP'] }],
    ['FATAL_WARNING', { warning_tags: ['DECOMPILE_TIMEOUT'] }],
  ] as const)('fails exactly %s for %o', (gate, overrides) => {
    const res = evaluateRow(goldRow(overrides), null, P);
    expect(res.failing).toEqual([gate]);
    expect(res.rejectReason).toBe(gate);
    expect(res.isHighConfidence).toBe(false);
    // Not high-confidence, eligible: SILVER while the join is strong, BRONZE when it is only weak.
    expect(res.tier).toBe(gate === 'NOT_JOINED_STRONG' ? 'BRONZE' : 'SILVER');
  });

  it('acts through evaluateRow: the weak threshold decides BRONZE against no tier', () => {
    const row = goldRow({ pc_overlap_ratio: 0.5 });
    const atDefault = evaluateRow(row, null, P);
    expect(atDefault.matchKind).toBe('JOINED_WEAK');
    expect(atDefault.failing).toEqual(['NOT_JOINED_STRONG']);
    expect(atDefault.tier).toBe('BRONZE');
    const stricter = evaluateRow(row, null, { ...P, weakOverlap: 0.6 });
    expect(stricter.matchKind).toBe('NO_MATCH');
    expect(stricter.tier).toBe('');
  });

  it('recomputes a multi-candidate row from its candidates', () => {
    // Two candidates far apart: MATCH, but not unique until the maximum is raised.
    const row = goldRow({ align_n_candidates: 2, align_overlap_ratio: 0.97 });
    const candidates = [cand(0.97, 'a'), cand(0.3, 'b')];
    expect(evaluateRow(row, candidates, P)).toMatchObject({ alignVerdict: 'MATCH', failing: ['ALIGN_NOT_UNIQUE'], tier: 'SILVER' });
    expect(evaluateRow(row, candidates, { ...P, maxAlignCandidates: 2 })).toMatchObject({ failing: [], tier: 'GOLD' });
    // Two candidates close together: AMBIGUOUS whatever the maximum.
    const tied = [cand(0.97, 'a'), cand(0.96, 'b')];
    expect(evaluateRow(row, tied, { ...P, maxAlignCandidates: 2 })).toMatchObject({ alignVerdict: 'AMBIGUOUS', rejectReason: 'ALIGN_NOT_MATCH' });
  });

  it('does not treat non-fatal warnings or a missing CFG grade as failures', () => {
    const res = evaluateRow(
      goldRow({ warning_tags: ['DECOMPILER_INTERNAL_WARNING'], cfg_completeness: null }),
      null,
      P,
    );
    expect(res.failing).toEqual([]);
  });

  it('keeps the ratio gate inclusive at the threshold', () => {
    expect(evaluateRow(goldRow({ align_overlap_ratio: 0.95 }), null, P).failing).toEqual([]);
  });

  it('skips a switched-off gate in the ladder and still reports its outcome', () => {
    const params: GateParams = { ...P, enabled: { ...P.enabled, NOT_JOINED_STRONG: false } };
    const res = evaluateRow(goldRow({ pc_overlap_ratio: 0.875 }), null, params);
    expect(res.pass.NOT_JOINED_STRONG).toBe(false);
    expect(res.failing).toEqual(['NOT_JOINED_STRONG']);
    expect(res.rejectReason).toBeNull();
    expect(res.tier).toBe('GOLD');
  });

  it('lets more candidates through when the maximum is raised', () => {
    const row = goldRow({ align_n_candidates: 3 });
    expect(evaluateRow(row, null, P).failing).toEqual(['ALIGN_NOT_UNIQUE']);
    expect(evaluateRow(row, null, { ...P, maxAlignCandidates: 3 }).failing).toEqual([]);
  });

  it('uses the recomputed verdict when candidates are given', () => {
    const row = goldRow({ align_verdict: 'MATCH' });
    const res = evaluateRow(row, [cand(0.6)], P);
    expect(res.alignVerdict).toBe('NO_MATCH');
    expect(res.rejectReason).toBe('ALIGN_NOT_MATCH');
  });

  it('returns a pass entry for every gate', () => {
    expect(Object.keys(evaluateRow(goldRow(), null, P).pass)).toEqual([...GATE_IDS]);
  });
});

describe('recomputeAlignVerdict', () => {
  it('returns NO_MATCH without candidates or below the minimum line count', () => {
    expect(recomputeAlignVerdict([], P).verdict).toBe('NO_MATCH');
    expect(recomputeAlignVerdict([cand(1, 'h', 'a.i', 0)], P).verdict).toBe('NO_MATCH');
  });

  it('matches a unique best at or above the threshold', () => {
    expect(recomputeAlignVerdict([cand(0.7), cand(0.5)], P).verdict).toBe('MATCH');
    expect(recomputeAlignVerdict([cand(0.699)], P)).toMatchObject({ verdict: 'NO_MATCH', lowOverlap: true });
  });

  it('calls a near-tie ambiguous, inclusive at epsilon', () => {
    // 1 − 0.98 is exactly 0.02 only in decimal; pick binary-exact values.
    expect(recomputeAlignVerdict([cand(1), cand(0.984375)], P)).toMatchObject({ verdict: 'AMBIGUOUS', nearTies: 1 });
    expect(recomputeAlignVerdict([cand(1), cand(0.97)], P).verdict).toBe('MATCH');
    expect(recomputeAlignVerdict([cand(0.75), cand(0.75)], { ...P, alignNearTieEpsilon: 0 }).verdict).toBe('AMBIGUOUS');
  });

  it('keeps a low-overlap near-tie NO_MATCH unless it is a header replication', () => {
    expect(recomputeAlignVerdict([cand(0.5, 'x', 'a.i'), cand(0.5, 'y', 'b.i')], P).verdict).toBe('NO_MATCH');
    expect(recomputeAlignVerdict([cand(0.5, 'x', 'a.i'), cand(0.5, 'x', 'b.i')], P)).toMatchObject({
      verdict: 'AMBIGUOUS',
      headerReplication: true,
    });
    // Same hash in the same translation unit is not a replication.
    expect(recomputeAlignVerdict([cand(0.5, 'x', 'a.i'), cand(0.5, 'x', 'a.i')], P).verdict).toBe('NO_MATCH');
  });
});
