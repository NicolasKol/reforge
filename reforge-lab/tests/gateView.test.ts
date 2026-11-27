/**
 * Gates-view state logic: the reducer on its own, and the selectors on the
 * real bundles. The expected numbers below come from sources independent of
 * this code: the published yield table, FIX_BRANCH_STATUS.md §6, and the
 * gate analysis in journal_work/recursive_why/WHY_CHAINS.md (chains 1, 2, 5, 12).
 */
import { describe, expect, it } from 'vitest';
import type { Level } from '../src/core/bundle.ts';
import { publishedParams } from '../src/core/gates.ts';
import type { GateId } from '../src/core/gates.ts';
import {
  computeGateView,
  disabledGates,
  gateViewReducer,
  initGateView,
  isModified,
  modifications,
  normalizeThreshold,
} from '../src/state/gateView.ts';
import type { GateViewAction, GateViewState } from '../src/state/gateView.ts';
import { loadBundle } from './helpers.ts';

const DEFAULTS = publishedParams({ tierRequiresName: false });

function run(state: GateViewState, ...actions: GateViewAction[]): GateViewState {
  return actions.reduce(gateViewReducer, state);
}

describe('gateViewReducer', () => {
  const initial = initGateView(DEFAULTS);

  it('starts on the published parameters, unmodified', () => {
    expect(initial.params).toBe(DEFAULTS);
    expect(isModified(initial)).toBe(false);
    expect(modifications(initial)).toEqual([]);
  });

  it('sets a threshold and reports it as a modification', () => {
    const s = run(initial, { type: 'setThreshold', key: 'alignRatioMin', value: 0.7 });
    expect(s.params.alignRatioMin).toBe(0.7);
    expect(initial.params.alignRatioMin).toBe(0.95); // no mutation
    expect(modifications(s)).toEqual([{ label: 'Overlap ratio, minimum', from: '0.95', to: '0.7' }]);
  });

  it('clamps thresholds to their range and rounds the candidate maximum', () => {
    expect(normalizeThreshold('strongOverlap', 1.4)).toBe(1);
    expect(normalizeThreshold('strongOverlap', -3)).toBe(0);
    expect(normalizeThreshold('maxAlignCandidates', 0)).toBe(1);
    expect(normalizeThreshold('maxAlignCandidates', 2.6)).toBe(3);
    expect(run(initial, { type: 'setThreshold', key: 'weakOverlap', value: 7 }).params.weakOverlap).toBe(1);
  });

  it('ignores input that is not a number', () => {
    expect(run(initial, { type: 'setThreshold', key: 'alignRatioMin', value: Number.NaN })).toBe(initial);
    expect(run(initial, { type: 'setThreshold', key: 'alignRatioMin', value: Infinity })).toBe(initial);
  });

  it('returns the same state when nothing changes', () => {
    expect(run(initial, { type: 'setThreshold', key: 'alignRatioMin', value: 0.95 })).toBe(initial);
    expect(run(initial, { type: 'setScope', scope: 'eligible' })).toBe(initial);
    expect(run(initial, { type: 'reset' })).toBe(initial);
  });

  it('switches gates off and on', () => {
    const off = run(initial, { type: 'toggleGate', id: 'ALIGN_RATIO_LOW' });
    expect(off.params.enabled.ALIGN_RATIO_LOW).toBe(false);
    expect(disabledGates(off.params)).toEqual(['ALIGN_RATIO_LOW']);
    expect(modifications(off)).toEqual([{ label: 'Gate 4 Overlap ratio', from: 'on', to: 'off' }]);
    const on = run(off, { type: 'toggleGate', id: 'ALIGN_RATIO_LOW' });
    expect(isModified(on)).toBe(false);
  });

  it('resets every setting but keeps the view options', () => {
    const s = run(
      initial,
      { type: 'setThreshold', key: 'strongOverlap', value: 0.8 },
      { type: 'toggleGate', id: 'CFG_LOW' },
      { type: 'setTierRequiresName', value: true },
      { type: 'setScope', scope: 'all' },
      { type: 'setDenominator', denominator: 'inventory' },
    );
    expect(modifications(s)).toHaveLength(3);
    const reset = run(s, { type: 'reset' });
    expect(reset.params).toBe(DEFAULTS);
    expect(reset.scope).toBe('all');
    expect(reset.denominator).toBe('inventory');
  });

  it('takes new defaults when another dataset is loaded', () => {
    const modified = run(initial, { type: 'setThreshold', key: 'strongOverlap', value: 0.5 });
    const other = publishedParams({ tierRequiresName: true });
    const loaded = run(modified, { type: 'load', defaults: other });
    expect(loaded.params).toBe(other);
    expect(loaded.defaults).toBe(other);
    expect(isModified(loaded)).toBe(false);
  });
});

function golds(view: { currentYield: { gold: number }[] }): number[] {
  return view.currentYield.map((y) => y.gold);
}

describe('computeGateView — published dataset', () => {
  const bundle = loadBundle('published');
  const initial = initGateView(publishedParams({ tierRequiresName: bundle.policy.tier_requires_name }));
  const view = (...actions: GateViewAction[]) => computeGateView(bundle, run(initial, ...actions));

  it('gives the published yield at the published parameters', () => {
    const v = view();
    expect(v.currentYield.map((y) => [y.gold, y.eligible])).toEqual([
      [197, 226],
      [121, 163],
      [92, 134],
      [85, 129],
    ]);
    expect(v.currentYield.map((y) => (y.yieldEligible! * 100).toFixed(1))).toEqual(['87.2', '74.2', '68.7', '65.9']);
    expect(v.transitions).toEqual([]);
    expect(v.currentYield).toEqual(v.baselineYield);
  });

  it('counts 215 functions in the fixed -O0 inventory and follows them down', () => {
    const v = view();
    expect(v.currentYield.map((y) => y.inventory)).toEqual([215, 215, 215, 215]);
    expect(v.currentYield.map((y) => y.present)).toEqual([215, 163, 134, 129]);
    expect(v.currentYield.map((y) => y.goldInInventory)).toEqual([197, 121, 92, 85]);
    expect(v.currentYield.every((y) => y.goldOutsideDenominator === 0)).toBe(true);
  });

  it('reproduces the independent gate-failure patterns of the gate analysis', () => {
    const table = Object.fromEntries(
      view().patterns.map((p) => [p.gates.join('+') || 'all pass', Object.values(p.byLevel)]),
    );
    expect(table).toEqual({
      'all pass': [197, 121, 92, 85],
      'ALIGN_NOT_MATCH+ALIGN_NOT_UNIQUE': [29, 0, 0, 0],
      'ALIGN_NOT_MATCH+ALIGN_NOT_UNIQUE+ALIGN_RATIO_LOW': [0, 10, 18, 18],
      'ALIGN_NOT_UNIQUE': [0, 2, 2, 2],
      'ALIGN_NOT_UNIQUE+ALIGN_RATIO_LOW': [0, 10, 11, 13],
      'ALIGN_RATIO_LOW': [0, 1, 1, 1],
      'NOT_JOINED_STRONG': [0, 19, 10, 10],
    });
  });

  it('shows that four of the eight gates never fail inside the denominator', () => {
    const totals = (id: GateId) => view().matrix.reduce((n, m) => n + m.independent[id], 0);
    expect(totals('ORACLE_NOT_ACCEPT')).toBe(0);
    expect(totals('IS_NOISE_FUNCTION')).toBe(0);
    expect(totals('CFG_LOW')).toBe(0);
    expect(totals('FATAL_WARNING')).toBe(0);
    expect(totals('ALIGN_RATIO_LOW')).toBeGreaterThan(0);
  });

  it('shows the ladder hiding the ratio gate behind the gates before it', () => {
    const m = view().matrix;
    const sum = (pick: (l: (typeof m)[number]) => number) => m.reduce((n, l) => n + pick(l), 0);
    // Fails on 83 rows, is logged as the reason for 3, decides 3 alone.
    expect(sum((l) => l.independent.ALIGN_RATIO_LOW)).toBe(83);
    expect(sum((l) => l.firstFailing.ALIGN_RATIO_LOW)).toBe(3);
    expect(sum((l) => l.sole.ALIGN_RATIO_LOW)).toBe(3);
    // First-failing counts add up to the rows that are not high-confidence.
    for (const level of m) {
      const logged = Object.values(level.firstFailing).reduce((a, b) => a + b, 0);
      expect(logged).toBe(level.rows - level.allPass);
    }
  });

  it('matches the stored hc_reject_reason counts when all rows are in scope', () => {
    const v = view({ type: 'setScope', scope: 'all' });
    const logged: Record<string, number> = {};
    for (const level of v.matrix) {
      for (const [id, n] of Object.entries(level.firstFailing)) logged[id] = (logged[id] ?? 0) + n;
    }
    const stored: Record<string, number> = {};
    for (const row of bundle.functions) {
      if (row.hc_reject_reason !== null) stored[row.hc_reject_reason] = (stored[row.hc_reject_reason] ?? 0) + 1;
    }
    for (const [id, n] of Object.entries(logged)) expect(n, id).toBe(stored[id] ?? 0);
  });

  it('finds the 0.95 ratio gate inert between 0.76 and 1.0', () => {
    // Every step of 0.005 from 0.76 to 1.0; the numerator is an integer, so no float drift in the grid.
    let checked = 0;
    for (let n = 152; n <= 200; n += 1) {
      const value = n / 200;
      const v = view({ type: 'setThreshold', key: 'alignRatioMin', value });
      expect(v.transitions, `alignRatioMin=${value}`).toEqual([]);
      checked += 1;
    }
    expect(checked).toBe(49);
  });

  it('promotes one function per level when the ratio gate drops to 0.70', () => {
    const v = view({ type: 'setThreshold', key: 'alignRatioMin', value: 0.7 });
    expect(v.transitions.map((t) => [t.row.dwarf_function_name, t.row.opt, t.from, t.to, t.gates])).toEqual([
      ['print_divider', 'O1', 'SILVER', 'GOLD', ['ALIGN_RATIO_LOW']],
      ['print_divider', 'O2', 'SILVER', 'GOLD', ['ALIGN_RATIO_LOW']],
      ['print_divider', 'O3', 'SILVER', 'GOLD', ['ALIGN_RATIO_LOW']],
    ]);
    expect(v.transitionGroups).toEqual([{ from: 'SILVER', to: 'GOLD', count: 3 }]);
    expect(golds(v)).toEqual([197, 122, 93, 86]);
  });

  it('turns the strong-join threshold into a size filter', () => {
    // 0.8 admits the 6–8 byte functions the lost byte pushed below 0.9: the
    // "byte restored" column of chain 1 (140/101/94) minus the seven one-byte
    // functions at -O1, whose overlap is zero and which no threshold recovers.
    const lowered = view({ type: 'setThreshold', key: 'strongOverlap', value: 0.8 });
    expect(golds(lowered)).toEqual([197, 133, 101, 94]);
    expect(lowered.transitions.every((t) => t.from === 'BRONZE' && t.to === 'GOLD')).toBe(true);
    expect(lowered.transitions.every((t) => t.gates.join() === 'NOT_JOINED_STRONG')).toBe(true);
    expect(lowered.transitions.every((t) => t.row.dwarf_total_range_bytes <= 8)).toBe(true);
    // 0.95 removes everything under 20 bytes.
    const raised = view({ type: 'setThreshold', key: 'strongOverlap', value: 0.95 });
    expect(raised.currentYield[0]!.gold).toBeLessThan(197);
    const demoted = raised.transitions.filter((t) => t.from === 'GOLD');
    expect(demoted.length).toBeGreaterThan(0);
    expect(demoted.every((t) => t.row.dwarf_total_range_bytes < 20)).toBe(true);
  });

  it('removes the nameless BRONZE rows when the name rule is switched on', () => {
    const v = view({ type: 'setTierRequiresName', value: true });
    expect(v.transitions).toHaveLength(37);
    expect(v.transitions.every((t) => t.from === 'BRONZE' && t.to === '' && t.nameRule)).toBe(true);
    expect(golds(v)).toEqual([197, 121, 92, 85]);
  });

  it('reports a switched-off gate as the cause of the rows it releases', () => {
    const v = view({ type: 'toggleGate', id: 'ALIGN_NOT_UNIQUE' });
    expect(v.transitions.length).toBeGreaterThan(0);
    for (const t of v.transitions) {
      expect(t.to).toBe('GOLD');
      expect(t.gates).toContain('ALIGN_NOT_UNIQUE');
    }
    // The independent matrix does not change when a gate is switched off.
    expect(v.matrix.map((m) => m.independent)).toEqual(view().matrix.map((m) => m.independent));
  });

  it('finds the stage-3 MATCH threshold tier-inert: verdicts move, tiers do not', () => {
    // Measured, not assumed: every row whose verdict a different threshold
    // changes also fails gate 3 or gate 4, so no tier moves anywhere in 0.3–1.0.
    for (const value of [0.3, 0.5, 0.6, 0.8, 0.9, 0.99, 1.0]) {
      const v = view({ type: 'setThreshold', key: 'alignMatchThreshold', value });
      const verdictChanges = v.current.filter((r, i) => r.alignVerdict !== v.baseline[i]!.alignVerdict).length;
      expect(verdictChanges, `alignMatchThreshold=${value}`).toBeGreaterThan(0);
      expect(v.transitions, `alignMatchThreshold=${value}`).toEqual([]);
    }
  });

  it('finds the stage-3 near-tie epsilon inert: no verdict changes between 0 and 0.3', () => {
    for (const value of [0, 0.01, 0.05, 0.1, 0.3]) {
      const v = view({ type: 'setThreshold', key: 'alignNearTieEpsilon', value });
      const verdictChanges = v.current.filter((r, i) => r.alignVerdict !== v.baseline[i]!.alignVerdict).length;
      expect(verdictChanges, `alignNearTieEpsilon=${value}`).toBe(0);
    }
  });

  it('names a cause for every tier change, also when no gate is involved', () => {
    const settings: GateViewAction[][] = [
      // The weak threshold alone decides BRONZE against no tier.
      [{ type: 'setThreshold', key: 'weakOverlap', value: 0.9 }],
      // With gate 5 off, the strong threshold alone decides SILVER against BRONZE.
      [{ type: 'toggleGate', id: 'NOT_JOINED_STRONG' }, { type: 'setThreshold', key: 'strongOverlap', value: 0.99 }],
      [{ type: 'setThreshold', key: 'strongOverlap', value: 0.8 }, { type: 'setTierRequiresName', value: true }],
    ];
    for (const actions of settings) {
      const v = view(...actions);
      expect(v.transitions.length).toBeGreaterThan(0);
      for (const t of v.transitions) {
        const hasCause = t.gates.length > 0 || t.matchKind !== null || t.alignVerdict !== null || t.nameRule;
        expect(hasCause, `${t.row.key} ${t.from}>${t.to}`).toBe(true);
      }
    }
    const weak = view({ type: 'setThreshold', key: 'weakOverlap', value: 0.9 });
    expect(weak.transitionGroups).toEqual([{ from: 'BRONZE', to: '', count: 34 }]);
    expect(weak.transitions.every((t) => t.gates.length === 0 && t.matchKind?.join('>') === 'JOINED_WEAK>NO_MATCH')).toBe(true);
  });

  it('keeps the logged column honest when a gate is switched off', () => {
    const v = view({ type: 'toggleGate', id: 'ALIGN_NOT_MATCH' });
    const sum = (pick: (l: (typeof v.matrix)[number]) => number) => v.matrix.reduce((n, l) => n + pick(l), 0);
    // The switched-off gate still fails on its own on 75 rows, but is never logged.
    expect(sum((l) => l.independent.ALIGN_NOT_MATCH)).toBe(75);
    expect(sum((l) => l.firstFailing.ALIGN_NOT_MATCH)).toBe(0);
    // Every row it used to hide now logs the next gate in the ladder.
    expect(sum((l) => l.firstFailing.ALIGN_NOT_UNIQUE)).toBe(115);
    // Logged rows are exactly the rows that are not high-confidence under these settings.
    for (const level of v.matrix) {
      const logged = Object.values(level.firstFailing).reduce((a, b) => a + b, 0);
      const notHighConfidence = bundle.functions.filter(
        (r, i) => r.opt === level.level && r.eligible_for_gold && !v.current[i]!.isHighConfidence,
      ).length;
      expect(logged).toBe(notHighConfidence);
    }
  });

  it('feeds a changed stage-3 threshold through gate 2 once gate 3 stops masking it', () => {
    // run_bytecode_safe: MATCH at 0.976–0.978 with two candidates.
    const twoCandidates = { type: 'setThreshold', key: 'maxAlignCandidates', value: 2 } as const;
    const promoted = (v: ReturnType<typeof view>) =>
      v.transitions.filter((t) => t.row.dwarf_function_name === 'run_bytecode_safe' && t.to === 'GOLD').length;
    expect(promoted(view(twoCandidates))).toBe(3);
    const strict = view(twoCandidates, { type: 'setThreshold', key: 'alignMatchThreshold', value: 0.99 });
    expect(promoted(strict)).toBe(0);
    const row = bundle.functions.findIndex((r) => r.dwarf_function_name === 'run_bytecode_safe' && r.opt === 'O1');
    expect(strict.current[row]!.alignVerdict).toBe('NO_MATCH');
    expect(strict.current[row]!.rejectReason).toBe('ALIGN_NOT_MATCH');
  });
});

describe('computeGateView — fix-branch replay', () => {
  const bundle = loadBundle('fix-replay');
  const initial = initGateView(publishedParams({ tierRequiresName: bundle.policy.tier_requires_name }));

  it('gives the yield the fix-branch status reports', () => {
    const v = computeGateView(bundle, initial);
    expect(v.currentYield.map((y) => [y.gold, y.eligible])).toEqual([
      [197, 226],
      [141, 164],
      [114, 151],
      [108, 148],
    ]);
    expect(v.currentYield.map((y) => (y.yieldEligible! * 100).toFixed(1))).toEqual(['87.2', '86.0', '75.5', '73.0']);
    expect(v.currentYield.map((y) => y.inventory)).toEqual([215, 215, 215, 215]);
  });

  it('leaves the strong-join gate binding on one function only', () => {
    const v = computeGateView(bundle, initial);
    const byLevel: Record<Level, number> = { O0: 0, O1: 0, O2: 0, O3: 0 };
    for (const m of v.matrix) byLevel[m.level] = m.independent.NOT_JOINED_STRONG;
    expect(byLevel).toEqual({ O0: 0, O1: 0, O2: 1, O3: 1 });
    const weak = bundle.functions.filter((r) => r.ghidra_match_kind === 'JOINED_WEAK');
    expect(weak.map((r) => r.dwarf_function_name)).toEqual(['format_int_array', 'format_int_array']);
  });

  it('is insensitive to the strong-join threshold between 0.67 and 1.0', () => {
    for (const value of [0.67, 0.8, 0.95, 1.0]) {
      const v = computeGateView(bundle, gateViewReducer(initial, { type: 'setThreshold', key: 'strongOverlap', value }));
      expect(v.transitions, `strongOverlap=${value}`).toEqual([]);
    }
  });
});
