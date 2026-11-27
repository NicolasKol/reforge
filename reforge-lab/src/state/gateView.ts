/**
 * State of the Gates view: the parameters being tried, held against the
 * dataset's own (published) parameters. Reducer + selectors, no React.
 */

import type { Bundle } from '../core/bundle.ts';
import { GATES, GATE_IDS } from '../core/gates.ts';
import type { GateId, GateParams, GateResult } from '../core/gates.ts';
import {
  evaluateBundle,
  failurePatterns,
  gateMatrix,
  tierTransitions,
  transitionGroups,
  yieldByLevel,
} from '../core/stats.ts';
import type {
  FailurePattern,
  GateMatrixLevel,
  LevelYield,
  Scope,
  StrongJoinSizes,
  ThresholdMargin,
  Transition,
  TransitionGroup,
} from '../core/stats.ts';

export type ThresholdKey =
  | 'alignMatchThreshold'
  | 'alignNearTieEpsilon'
  | 'maxAlignCandidates'
  | 'alignRatioMin'
  | 'strongOverlap'
  | 'weakOverlap';

export interface ThresholdSpec {
  key: ThresholdKey;
  label: string;
  /** Where the value lives in the pipeline. */
  source: string;
  min: number;
  max: number;
  step: number;
  integer: boolean;
}

export const THRESHOLDS: readonly ThresholdSpec[] = [
  { key: 'alignRatioMin', label: 'Overlap ratio, minimum', source: 'gate 4 · verdict.py', min: 0, max: 1, step: 0.005, integer: false },
  { key: 'maxAlignCandidates', label: 'Candidates, maximum', source: 'gate 3 · verdict.py', min: 1, max: 30, step: 1, integer: true },
  { key: 'strongOverlap', label: 'Strong address join, minimum ratio', source: 'gate 5 · profile.py', min: 0, max: 1, step: 0.005, integer: false },
  { key: 'weakOverlap', label: 'Weak address join, minimum ratio', source: 'BRONZE floor · profile.py', min: 0, max: 1, step: 0.005, integer: false },
  { key: 'alignMatchThreshold', label: 'Alignment MATCH, minimum ratio', source: 'stage 3 · feeds gate 2', min: 0, max: 1, step: 0.005, integer: false },
  { key: 'alignNearTieEpsilon', label: 'Alignment near-tie epsilon', source: 'stage 3 · feeds gate 2', min: 0, max: 1, step: 0.005, integer: false },
];

const SPEC_BY_KEY = new Map(THRESHOLDS.map((s) => [s.key, s]));

export type Denominator = 'eligible' | 'inventory';

export interface GateViewState {
  /** The parameters the dataset was produced with. */
  defaults: GateParams;
  params: GateParams;
  /** Rows the failure matrix counts. */
  scope: Scope;
  /** Denominator the yield curve is drawn against. */
  denominator: Denominator;
}

export type GateViewAction =
  | { type: 'setThreshold'; key: ThresholdKey; value: number }
  | { type: 'toggleGate'; id: GateId }
  | { type: 'setTierRequiresName'; value: boolean }
  | { type: 'setScope'; scope: Scope }
  | { type: 'setDenominator'; denominator: Denominator }
  | { type: 'reset' }
  | { type: 'load'; defaults: GateParams };

export function initGateView(defaults: GateParams): GateViewState {
  return { defaults, params: defaults, scope: 'eligible', denominator: 'eligible' };
}

/** Clamp a threshold to its range; null when the input is not a number. */
export function normalizeThreshold(key: ThresholdKey, value: number): number | null {
  const spec = SPEC_BY_KEY.get(key);
  if (!spec || !Number.isFinite(value)) return null;
  const v = spec.integer ? Math.round(value) : value;
  return Math.min(spec.max, Math.max(spec.min, v));
}

export function gateViewReducer(state: GateViewState, action: GateViewAction): GateViewState {
  switch (action.type) {
    case 'setThreshold': {
      const value = normalizeThreshold(action.key, action.value);
      if (value === null || value === state.params[action.key]) return state;
      return { ...state, params: { ...state.params, [action.key]: value } };
    }
    case 'toggleGate':
      return {
        ...state,
        params: {
          ...state.params,
          enabled: { ...state.params.enabled, [action.id]: !state.params.enabled[action.id] },
        },
      };
    case 'setTierRequiresName':
      if (action.value === state.params.tierRequiresName) return state;
      return { ...state, params: { ...state.params, tierRequiresName: action.value } };
    case 'setScope':
      return action.scope === state.scope ? state : { ...state, scope: action.scope };
    case 'setDenominator':
      return action.denominator === state.denominator ? state : { ...state, denominator: action.denominator };
    case 'reset':
      return state.params === state.defaults ? state : { ...state, params: state.defaults };
    case 'load':
      return initGateView(action.defaults);
  }
}

export interface Modification {
  label: string;
  from: string;
  to: string;
}

/** Every setting that differs from the dataset's own parameters. */
export function modifications(state: GateViewState): Modification[] {
  const out: Modification[] = [];
  for (const spec of THRESHOLDS) {
    const a = state.defaults[spec.key];
    const b = state.params[spec.key];
    if (a !== b) out.push({ label: spec.label, from: String(a), to: String(b) });
  }
  for (const gate of GATES) {
    const a = state.defaults.enabled[gate.id];
    const b = state.params.enabled[gate.id];
    if (a !== b) out.push({ label: `Gate ${gate.n} ${gate.label}`, from: a ? 'on' : 'off', to: b ? 'on' : 'off' });
  }
  if (state.defaults.tierRequiresName !== state.params.tierRequiresName) {
    out.push({
      label: 'Tier requires a name',
      from: state.defaults.tierRequiresName ? 'on' : 'off',
      to: state.params.tierRequiresName ? 'on' : 'off',
    });
  }
  return out;
}

export function isModified(state: GateViewState): boolean {
  return modifications(state).length > 0;
}

export function disabledGates(params: GateParams): GateId[] {
  return GATE_IDS.filter((id) => !params.enabled[id]);
}

export interface GateViewModel {
  baseline: GateResult[];
  current: GateResult[];
  baselineYield: LevelYield[];
  currentYield: LevelYield[];
  transitions: Transition[];
  transitionGroups: TransitionGroup[];
  matrix: GateMatrixLevel[];
  patterns: FailurePattern[];
}

/**
 * Everything the Gates view shows, for one bundle and one state.
 * `baseline` may be passed in when the caller has it cached.
 */
export function computeGateView(
  bundle: Bundle,
  state: GateViewState,
  baseline: GateResult[] = evaluateBundle(bundle, state.defaults),
): GateViewModel {
  const current = state.params === state.defaults ? baseline : evaluateBundle(bundle, state.params);
  const rows = bundle.functions;
  const transitions = tierTransitions(rows, baseline, state.defaults, current, state.params);
  return {
    baseline,
    current,
    baselineYield: yieldByLevel(rows, baseline.map((r) => r.tier)),
    currentYield: yieldByLevel(rows, current.map((r) => r.tier)),
    transitions,
    transitionGroups: transitionGroups(transitions),
    matrix: gateMatrix(rows, current, state.scope),
    patterns: failurePatterns(rows, current, state.scope),
  };
}

// ── Threshold field: what text to show, and whether it stands for the value in use ──

/**
 * The text to keep in a number field after the user typed `raw`. Only text that
 * stands for the value that will be used is kept; an out-of-range entry is
 * replaced at once by the clamped value (null = show the value in use). Text
 * that is not a number is kept, and marked invalid by `thresholdFieldView`.
 */
export function draftAfterInput(key: ThresholdKey, raw: string): string | null {
  const typed = Number.parseFloat(raw);
  const applied = normalizeThreshold(key, typed);
  return applied === null || applied === typed ? raw : null;
}

export interface ThresholdFieldView {
  text: string;
  /** The text does not stand for the value in use. */
  invalid: boolean;
  /** The value the computation uses. */
  inUse: number;
}

export function thresholdFieldView(key: ThresholdKey, draft: string | null, value: number): ThresholdFieldView {
  if (draft === null) return { text: String(value), invalid: false, inUse: value };
  const applied = normalizeThreshold(key, Number.parseFloat(draft));
  return { text: draft, invalid: applied === null || applied !== value, inUse: value };
}

// ── Tier-changes filter ─────────────────────────────────────────────────────

export function transitionGroupId(from: string, to: string): string {
  return `${from}>${to}`;
}

/** A filter whose group no longer exists resolves to none. */
export function resolveTransitionFilter(
  filter: string | null,
  groups: readonly { from: string; to: string }[],
): string | null {
  return groups.some((g) => transitionGroupId(g.from, g.to) === filter) ? filter : null;
}

// ── Readouts ────────────────────────────────────────────────────────────────

const rowsOf = (n: number) => `${n} row${n === 1 ? '' : 's'}`;

/**
 * A bound with at most six decimals, rounded inward: the lower end up, the
 * upper end down. The printed interval is then never wider than the true one
 * (10/11 prints as 0.90909, not as 0.9091, at which rows already change).
 */
export function formatBound(v: number, end: 'lower' | 'upper'): string {
  let n = Number(v.toFixed(6));
  if (end === 'lower' && n < v) n += 1e-6;
  if (end === 'upper' && n > v) n -= 1e-6;
  return String(Number(n.toFixed(6)));
}

/** One line: the interval in which the threshold changes no tier, and how many rows change beyond each end. */
export function formatMargin(m: ThresholdMargin, max = 1): string {
  const lo = m.below === null ? '[0' : `(${formatBound(m.below.at, 'lower')}`;
  const hi = m.above === null ? String(max) : formatBound(m.above.at, 'upper');
  const lower = m.below === null ? 'lower: no change' : `lower: ${rowsOf(m.below.rows)} change`;
  const higher = m.above === null ? 'higher: no change' : `higher: ${rowsOf(m.above.rows)} change`;
  return `No tier change in ${lo}, ${hi}] · ${lower} · ${higher}`;
}

export function formatStrongJoinSizes(s: StrongJoinSizes): string {
  if (s.alone === 0) return 'Gate 5 decides no row alone';
  const range = `${s.aloneMinBytes}–${s.aloneMaxBytes} bytes`;
  if (s.passingMinBytes === null) return `Gate 5 alone: ${rowsOf(s.alone)}, ${range} · no row passes`;
  // "n of m shorter than the smallest passing function" is the size-filter reading, in numbers.
  return (
    `Gate 5 alone: ${rowsOf(s.alone)}, ${range} · ${s.aloneShorterThanPassing} of ${s.alone} shorter than ` +
    `the smallest passing function (${s.passingMinBytes} byte${s.passingMinBytes === 1 ? '' : 's'})`
  );
}

/** Weak above strong is allowed (the pipeline has no such constraint); say what follows. */
export function overlapOrderNote(params: Pick<GateParams, 'strongOverlap' | 'weakOverlap'>): string | null {
  if (params.weakOverlap <= params.strongOverlap) return null;
  return 'Above the strong ratio: no row can be JOINED_WEAK.';
}
