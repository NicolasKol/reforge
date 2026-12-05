/**
 * Chart data: the numbers behind the six charts of the Corpus and Gates views.
 * Pure selectors over rows, gate results and the stage-3 alignment — counts,
 * shares and empirical distribution functions only. No statistics beyond
 * counting and sorting happen here, and nothing is drawn here.
 */

import { LEVELS } from './bundle.ts';
import type { Bundle, JoinedRow, Level, Tier } from './bundle.ts';
import { GATE_IDS } from './gates.ts';
import type { GateId, GateResult } from './gates.ts';
import { levelOf } from './stats.ts';

/** A count per level and over all levels. */
export type Tally = Record<Level | 'all', number>;

export function emptyTally(): Tally {
  return { O0: 0, O1: 0, O2: 0, O3: 0, all: 0 };
}

function bump(tally: Tally, level: Level, by = 1): void {
  tally[level] += by;
  tally.all += by;
}

function requireSameLength(what: string, rows: readonly unknown[], ...lists: readonly (readonly unknown[])[]): void {
  for (const list of lists) {
    if (list.length !== rows.length) throw new Error(`${what}: ${list.length} results for ${rows.length} rows`);
  }
}

// ── 1 · Confidence funnel ───────────────────────────────────────────────────

export interface FunnelStage {
  /** `ELIGIBLE` is the entry; every other stage is a gate, in ladder order. */
  id: 'ELIGIBLE' | GateId;
  /** False for a switched-off gate. The ladder skips it, so it removes nothing by construction. */
  enabled: boolean;
  /** Rows still in the funnel after this stage. */
  remaining: Tally;
  /** Rows this stage removed. null for the entry and for a switched-off gate: "off" is not "loses nothing". */
  lost: Tally | null;
  /** Switched-off gates only: rows still in the funnel here on which the gate fails on its own. */
  skipped: Tally | null;
}

export interface Funnel {
  stages: FunnelStage[];
  /** Rows left after the last stage that carry the tier GOLD (differs from the last stage only through the name rule). */
  gold: Tally;
}

/**
 * Rows eligible for gold, then those still passing after each gate in ladder
 * order. A row leaves at its first failing enabled gate, which is the gate the
 * pipeline logs as `hc_reject_reason`; what is left at the end is the
 * high-confidence set.
 */
export function confidenceFunnel(
  rows: readonly JoinedRow[],
  results: readonly GateResult[],
  enabled: Readonly<Record<GateId, boolean>>,
): Funnel {
  requireSameLength('confidenceFunnel', rows, results);
  const eligible = emptyTally();
  const gold = emptyTally();
  const lost = new Map<GateId, Tally>(GATE_IDS.map((id) => [id, emptyTally()]));
  const skipped = new Map<GateId, Tally>(GATE_IDS.map((id) => [id, emptyTally()]));

  rows.forEach((row, i) => {
    if (!row.eligible_for_gold) return;
    const level = levelOf(row);
    const res = results[i]!;
    bump(eligible, level);
    for (const id of GATE_IDS) {
      if (res.pass[id]) continue;
      if (enabled[id]) {
        bump(lost.get(id)!, level);
        return;
      }
      bump(skipped.get(id)!, level);
    }
    if (res.tier === 'GOLD') bump(gold, level);
  });

  const stages: FunnelStage[] = [{ id: 'ELIGIBLE', enabled: true, remaining: eligible, lost: null, skipped: null }];
  let remaining = eligible;
  for (const id of GATE_IDS) {
    if (enabled[id]) {
      const l = lost.get(id)!;
      const next = emptyTally();
      for (const k of [...LEVELS, 'all'] as const) next[k] = remaining[k] - l[k];
      remaining = next;
      stages.push({ id, enabled: true, remaining, lost: l, skipped: null });
    } else {
      stages.push({ id, enabled: false, remaining, lost: null, skipped: skipped.get(id)! });
    }
  }
  return { stages, gold };
}

// ── 2 · Alignment decision space ────────────────────────────────────────────

/** One stage-3 alignment pair: a DWARF function stage 3 tried to align. */
export interface AlignPoint {
  /** Index into bundle.functions (and into any GateResult list). */
  index: number;
  level: Level;
  /** `gap_count`: DWARF line rows not attributable to the best candidate. */
  gap: number;
  /** `overlap_ratio` of the best candidate. */
  ratio: number;
}

/** Every row whose alignment entry is a pair, in row order. Does not depend on any gate setting. */
export function alignmentPoints(bundle: Bundle): AlignPoint[] {
  const out: AlignPoint[] = [];
  bundle.functions.forEach((row, index) => {
    const entry = bundle.alignment[row.key];
    if (entry?.kind !== 'pair') return;
    if (!Number.isFinite(entry.gap_count) || !Number.isFinite(entry.overlap_ratio)) {
      throw new Error(`Alignment pair ${row.key} has no gap count or overlap ratio`);
    }
    out.push({ index, level: levelOf(row), gap: entry.gap_count, ratio: entry.overlap_ratio });
  });
  return out;
}

export const VERDICTS = ['MATCH', 'AMBIGUOUS', 'NO_MATCH'] as const;
export type Verdict = (typeof VERDICTS)[number];

function asVerdict(value: string | null, index: number): Verdict {
  if (value === 'MATCH' || value === 'AMBIGUOUS' || value === 'NO_MATCH') return value;
  throw new Error(`Row ${index} is an alignment pair with the verdict ${JSON.stringify(value)}`);
}

export type VerdictTally = Record<Verdict, Tally>;

function emptyVerdictTally(): VerdictTally {
  return { MATCH: emptyTally(), AMBIGUOUS: emptyTally(), NO_MATCH: emptyTally() };
}

export interface ScatterMark extends AlignPoint {
  verdict: Verdict;
  baselineVerdict: Verdict;
  /** Position among the marks that share this exact (gap, ratio), and how many share it. */
  slot: number;
  slots: number;
}

export interface AlignScatter {
  /** Pairs away from (gap 0, ratio 1.0): one mark each. */
  marks: ScatterMark[];
  /** Pairs at exactly gap 0 and ratio 1.0, counted instead of drawn. */
  perfect: VerdictTally;
  perfectTotal: number;
  /** All pairs by verdict under the current settings and under the baseline. */
  verdicts: VerdictTally;
  baselineVerdicts: VerdictTally;
  /** Pairs whose verdict differs from the baseline. */
  changed: number;
}

/**
 * The decision space under two evaluations of the same rows. The verdicts are
 * read from gate results the caller already holds; nothing is re-evaluated.
 */
export function alignmentScatter(
  points: readonly AlignPoint[],
  current: readonly GateResult[],
  baseline: readonly GateResult[],
): AlignScatter {
  const out: AlignScatter = {
    marks: [],
    perfect: emptyVerdictTally(),
    perfectTotal: 0,
    verdicts: emptyVerdictTally(),
    baselineVerdicts: emptyVerdictTally(),
    changed: 0,
  };
  const coincident = new Map<string, ScatterMark[]>();
  for (const p of points) {
    const now = current[p.index];
    const then = baseline[p.index];
    if (!now || !then) throw new Error(`alignmentScatter: no gate result for row ${p.index}`);
    const verdict = asVerdict(now.alignVerdict, p.index);
    const baselineVerdict = asVerdict(then.alignVerdict, p.index);
    bump(out.verdicts[verdict], p.level);
    bump(out.baselineVerdicts[baselineVerdict], p.level);
    if (verdict !== baselineVerdict) out.changed += 1;
    if (p.gap === 0 && p.ratio === 1) {
      bump(out.perfect[verdict], p.level);
      out.perfectTotal += 1;
      continue;
    }
    const mark: ScatterMark = { ...p, verdict, baselineVerdict, slot: 0, slots: 1 };
    const cell = `${p.gap}|${p.ratio}`;
    const group = coincident.get(cell);
    if (group) group.push(mark);
    else coincident.set(cell, [mark]);
    out.marks.push(mark);
  }
  for (const group of coincident.values()) {
    group.forEach((mark, slot) => {
      mark.slot = slot;
      mark.slots = group.length;
    });
  }
  return out;
}

// ── 3 / 6 · Empirical distribution functions ────────────────────────────────

export interface Ecdf {
  n: number;
  /** Distinct values, ascending. */
  xs: number[];
  /** `cum[i]`: number of values ≤ `xs[i]`. The share is `cum[i] / n`. */
  cum: number[];
}

/** The empirical distribution function of a list of finite numbers. */
export function ecdf(values: readonly number[]): Ecdf {
  for (const v of values) {
    if (!Number.isFinite(v)) throw new Error(`ecdf: ${String(v)} is not a finite number`);
  }
  const sorted = [...values].sort((a, b) => a - b);
  const xs: number[] = [];
  const cum: number[] = [];
  sorted.forEach((v, i) => {
    if (xs.length > 0 && xs[xs.length - 1] === v) cum[cum.length - 1] = i + 1;
    else {
      xs.push(v);
      cum.push(i + 1);
    }
  });
  return { n: sorted.length, xs, cum };
}

/** Number of values strictly below `x` (the pipeline's `ratio < threshold`). */
export function countBelow(e: Ecdf, x: number): number {
  let n = 0;
  for (let i = 0; i < e.xs.length && e.xs[i]! < x; i++) n = e.cum[i]!;
  return n;
}

/** Number of values at or below `x`. */
export function countAtOrBelow(e: Ecdf, x: number): number {
  let n = 0;
  for (let i = 0; i < e.xs.length && e.xs[i]! <= x; i++) n = e.cum[i]!;
  return n;
}

export type EcdfByLevel = Record<Level, Ecdf>;

function ecdfByLevel(values: Record<Level, number[]>): EcdfByLevel {
  return { O0: ecdf(values.O0), O1: ecdf(values.O1), O2: ecdf(values.O2), O3: ecdf(values.O3) };
}

/** Overlap ratio of every alignment pair, per level. */
export function overlapEcdfs(points: readonly AlignPoint[]): EcdfByLevel {
  const values: Record<Level, number[]> = { O0: [], O1: [], O2: [], O3: [] };
  for (const p of points) values[p.level].push(p.ratio);
  return ecdfByLevel(values);
}

export interface ShareBelow {
  level: Level;
  n: number;
  below: number;
  /** null when the level has no pairs. */
  share: number | null;
}

export function sharesBelow(ecdfs: EcdfByLevel, threshold: number): ShareBelow[] {
  return LEVELS.map((level) => {
    const e = ecdfs[level];
    const below = countBelow(e, threshold);
    return { level, n: e.n, below, share: e.n > 0 ? below / e.n : null };
  });
}

export type DecompilerMetric = 'placeholder_type_rate' | 'insn_to_c_ratio';

/** One stored decompiler number of the rows that carry `tier`, per level. */
export function tierMetricEcdfs(
  rows: readonly JoinedRow[],
  tiers: readonly Tier[],
  tier: Tier,
  metric: DecompilerMetric,
): EcdfByLevel {
  requireSameLength('tierMetricEcdfs', rows, tiers);
  const values: Record<Level, number[]> = { O0: [], O1: [], O2: [], O3: [] };
  rows.forEach((row, i) => {
    if (tiers[i] === tier) values[levelOf(row)].push(row[metric]);
  });
  return ecdfByLevel(values);
}

// ── 4 · Tier trajectories across levels ─────────────────────────────────────

export const TIER_STATES = ['GOLD', 'SILVER', 'BRONZE', 'absent'] as const;
/** `absent`: the function has no row that carries a tier at that level. */
export type TierState = (typeof TIER_STATES)[number];

export interface Trajectory {
  stableKey: string;
  testCase: string;
  name: string;
  /** One state per level, in LEVELS order. */
  states: TierState[];
}

export type TransitionMatrix = Record<TierState, Record<TierState, number>>;

export interface TrajectoryStep {
  from: Level;
  to: Level;
  /** `counts[a][b]`: functions in state `a` at `from` and `b` at `to`. */
  counts: TransitionMatrix;
  /** Tiered at `from`, absent at `to`. */
  exits: number;
  /** Of the exits: functions that still have a DWARF row at `to`, without a tier. */
  exitsWithRow: number;
  /** Absent at `from`, tiered at `to`. */
  entries: number;
  /** Tiered at both levels, and of those the ones in the same tier. */
  tieredBoth: number;
  sameTier: number;
}

export interface TrajectorySignature {
  /** The four states joined with `>`. */
  id: string;
  states: TierState[];
  count: number;
}

export interface TierTrajectories {
  /** One per stable key that carries a tier at some level, sorted by program and name. */
  functions: Trajectory[];
  steps: TrajectoryStep[];
  /** Ranked by count; equal counts in tier order. */
  signatures: TrajectorySignature[];
  /** Functions that carry a tier, per level (`all`: at any level). */
  tiered: Tally;
  /** Stable keys with more than one tiered row at some level (header functions, one DWARF entry per unit). */
  multiRowKeys: number;
  /** Of those, keys whose rows at one level do not all carry the same tier — the only place the counting rule decides anything. */
  mixedTierKeys: number;
  /** Rows without a stable key (no name): they cannot be followed and are left out. */
  namelessRows: number;
  /** Of the nameless rows, those that carry a tier, per level. */
  namelessTiered: Tally;
}

function emptyMatrix(): TransitionMatrix {
  const row = (): Record<TierState, number> => ({ GOLD: 0, SILVER: 0, BRONZE: 0, absent: 0 });
  return { GOLD: row(), SILVER: row(), BRONZE: row(), absent: row() };
}

/**
 * The state of one function at one level, from the tiers of its rows there:
 * the most frequent tier; with equal counts the higher tier (GOLD, SILVER,
 * BRONZE). No tiered row: absent.
 */
export function majorityTier(tiers: readonly Tier[]): TierState {
  let best: TierState = 'absent';
  let bestCount = 0;
  for (const tier of ['GOLD', 'SILVER', 'BRONZE'] as const) {
    const n = tiers.filter((t) => t === tier).length;
    if (n > bestCount) {
      best = tier;
      bestCount = n;
    }
  }
  return best;
}

/**
 * Follow every named function across the four levels by stable key.
 * `tiers[i]` is the tier of `rows[i]`. A function is in the table when at
 * least one of its rows carries a tier at some level.
 */
export function tierTrajectories(rows: readonly JoinedRow[], tiers: readonly Tier[]): TierTrajectories {
  requireSameLength('tierTrajectories', rows, tiers);
  interface Entry {
    testCase: string;
    name: string;
    tiered: Record<Level, Tier[]>;
    anyRow: Record<Level, boolean>;
  }
  const byKey = new Map<string, Entry>();
  let namelessRows = 0;
  const namelessTiered = emptyTally();

  rows.forEach((row, i) => {
    const level = levelOf(row);
    const tier = tiers[i]!;
    if (row.stable_key === null) {
      namelessRows += 1;
      if (tier !== '') bump(namelessTiered, level);
      return;
    }
    let entry = byKey.get(row.stable_key);
    if (!entry) {
      entry = {
        testCase: row.test_case,
        name: row.dwarf_function_name ?? '',
        tiered: { O0: [], O1: [], O2: [], O3: [] },
        anyRow: { O0: false, O1: false, O2: false, O3: false },
      };
      byKey.set(row.stable_key, entry);
    }
    entry.anyRow[level] = true;
    if (tier !== '') entry.tiered[level].push(tier);
  });

  const functions: Trajectory[] = [];
  const hasRow = new Map<string, Record<Level, boolean>>();
  const tiered = emptyTally();
  let multiRowKeys = 0;
  let mixedTierKeys = 0;
  for (const [stableKey, entry] of byKey) {
    if (LEVELS.every((level) => entry.tiered[level].length === 0)) continue;
    functions.push({
      stableKey,
      testCase: entry.testCase,
      name: entry.name,
      states: LEVELS.map((level) => majorityTier(entry.tiered[level])),
    });
    hasRow.set(stableKey, entry.anyRow);
    tiered.all += 1;
    for (const level of LEVELS) if (entry.tiered[level].length > 0) tiered[level] += 1;
    if (LEVELS.some((level) => entry.tiered[level].length > 1)) multiRowKeys += 1;
    if (LEVELS.some((level) => new Set(entry.tiered[level]).size > 1)) mixedTierKeys += 1;
  }
  functions.sort(
    (a, b) => a.testCase.localeCompare(b.testCase) || a.name.localeCompare(b.name) || a.stableKey.localeCompare(b.stableKey),
  );

  const steps: TrajectoryStep[] = [];
  for (let i = 0; i + 1 < LEVELS.length; i++) {
    const step: TrajectoryStep = {
      from: LEVELS[i]!,
      to: LEVELS[i + 1]!,
      counts: emptyMatrix(),
      exits: 0,
      exitsWithRow: 0,
      entries: 0,
      tieredBoth: 0,
      sameTier: 0,
    };
    for (const fn of functions) {
      const a = fn.states[i]!;
      const b = fn.states[i + 1]!;
      step.counts[a][b] += 1;
      if (a !== 'absent' && b === 'absent') {
        step.exits += 1;
        if (hasRow.get(fn.stableKey)![step.to]) step.exitsWithRow += 1;
      } else if (a === 'absent' && b !== 'absent') {
        step.entries += 1;
      } else if (a !== 'absent') {
        step.tieredBoth += 1;
        if (a === b) step.sameTier += 1;
      }
    }
    steps.push(step);
  }

  const bySignature = new Map<string, TrajectorySignature>();
  for (const fn of functions) {
    const id = trajectoryId(fn.states);
    const sig = bySignature.get(id);
    if (sig) sig.count += 1;
    else bySignature.set(id, { id, states: fn.states, count: 1 });
  }
  const rank = (s: TrajectorySignature) => s.states.map((t) => TIER_STATES.indexOf(t));
  const signatures = [...bySignature.values()].sort((a, b) => {
    if (a.count !== b.count) return b.count - a.count;
    const ra = rank(a);
    const rb = rank(b);
    for (let i = 0; i < ra.length; i++) if (ra[i] !== rb[i]) return ra[i]! - rb[i]!;
    return 0;
  });

  return { functions, steps, signatures, tiered, multiRowKeys, mixedTierKeys, namelessRows, namelessTiered };
}

export function trajectoryId(states: readonly TierState[]): string {
  return states.join('>');
}

// ── 5 · Candidate ambiguity ─────────────────────────────────────────────────

/** The stage-3 reason that marks a header function replicated into several translation units. */
export const HEADER_REPLICATION_REASON = 'HEADER_REPLICATION_COLLISION';

export interface AmbiguityLevel {
  level: Level | 'all';
  /** Alignment pairs at this level. */
  pairs: number;
  /** Exactly one candidate. */
  unique: number;
  /** Two or more candidates, and stage 3 gave the header-replication reason. */
  header: number;
  /** Two or more candidates for any other reason. */
  other: number;
  /** No candidate at all (none in the datasets exported so far; counted so that the parts always add up). */
  none: number;
}

/**
 * Alignment pairs by how many source candidates competed for them. Same rule
 * as PIPELINE_candidate_ambiguity.ipynb: unique = one candidate; a
 * multi-candidate pair is a header collision when its stage-3 reasons contain
 * HEADER_REPLICATION_COLLISION. The four levels, then all of them.
 */
export function candidateAmbiguity(bundle: Bundle): AmbiguityLevel[] {
  const empty = (level: Level | 'all'): AmbiguityLevel => ({ level, pairs: 0, unique: 0, header: 0, other: 0, none: 0 });
  const byLevel: Record<Level, AmbiguityLevel> = { O0: empty('O0'), O1: empty('O1'), O2: empty('O2'), O3: empty('O3') };
  const all = empty('all');
  for (const row of bundle.functions) {
    const entry = bundle.alignment[row.key];
    if (entry?.kind !== 'pair') continue;
    const n = entry.candidates.length;
    const part: keyof Omit<AmbiguityLevel, 'level' | 'pairs'> =
      n === 0 ? 'none' : n === 1 ? 'unique' : entry.reasons.includes(HEADER_REPLICATION_REASON) ? 'header' : 'other';
    for (const target of [byLevel[levelOf(row)], all]) {
      target.pairs += 1;
      target[part] += 1;
    }
  }
  return [...LEVELS.map((level) => byLevel[level]), all];
}
