/**
 * Derived tables over a bundle: parity with the stored values, yield under
 * both denominators, the gate-failure matrix, tier transitions, and the
 * grouping of rows into functions that can be followed across levels.
 * Pure functions; everything here is recomputed from rows + gate results.
 */

import { LEVELS, asTier, isLevel } from './bundle.ts';
import type { Bundle, JoinedRow, Level, Tier } from './bundle.ts';
import { GATE_IDS, evaluateRow, publishedParams } from './gates.ts';
import type { GateId, GateParams, GateResult, MatchKind } from './gates.ts';

// ── Evaluation ──────────────────────────────────────────────────────────────

/** One GateResult per bundle.functions row, same order. */
export function evaluateBundle(bundle: Bundle, params: GateParams): GateResult[] {
  return bundle.functions.map((row) => {
    const entry = bundle.alignment[row.key];
    return evaluateRow(row, entry?.kind === 'pair' ? entry.candidates : null, params);
  });
}

export function levelOf(row: JoinedRow): Level {
  if (!isLevel(row.opt)) throw new Error(`Row ${row.key} has an unknown optimization level ${row.opt}`);
  return row.opt;
}

/**
 * Per-level tables iterate over the known levels; a row at any other level
 * would simply not be counted. Refuse such input instead of undercounting.
 */
function requireKnownLevels(rows: readonly JoinedRow[]): void {
  for (const row of rows) levelOf(row);
}

function requireSameLength(what: string, rows: readonly JoinedRow[], ...lists: readonly (readonly unknown[])[]): void {
  for (const list of lists) {
    if (list.length !== rows.length) throw new Error(`${what}: ${list.length} results for ${rows.length} rows`);
  }
}

// ── Parity with the stored values ───────────────────────────────────────────

export interface ParityMismatch {
  key: string;
  field: 'confidence_tier' | 'is_high_confidence' | 'hc_reject_reason' | 'ghidra_match_kind' | 'align_verdict';
  path: 'stored-verdict' | 'recomputed-verdict';
  stored: string | boolean | null;
  computed: string | boolean | null;
}

export interface ParityReport {
  rows: number;
  /** Rows with a stage-3 pair, i.e. rows whose verdict is recomputed. */
  alignedRows: number;
  mismatches: ParityMismatch[];
}

/**
 * Compare the gate module at the pipeline's own parameters with what the
 * pipeline stored. Two passes: with the stored alignment verdict, and with
 * the verdict recomputed from the stored candidates.
 */
export function checkParity(bundle: Bundle): ParityReport {
  const params = publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });
  const mismatches: ParityMismatch[] = [];
  let alignedRows = 0;

  for (const row of bundle.functions) {
    const entry = bundle.alignment[row.key];
    const candidates = entry?.kind === 'pair' ? entry.candidates : null;
    if (candidates !== null) alignedRows += 1;

    const passes: [ParityMismatch['path'], GateResult][] = [
      ['stored-verdict', evaluateRow(row, null, params)],
    ];
    if (candidates !== null) passes.push(['recomputed-verdict', evaluateRow(row, candidates, params)]);

    for (const [path, res] of passes) {
      const checks: [ParityMismatch['field'], string | boolean | null, string | boolean | null][] = [
        ['confidence_tier', row.confidence_tier, res.tier],
        ['is_high_confidence', row.is_high_confidence, res.isHighConfidence],
        ['hc_reject_reason', row.hc_reject_reason, res.rejectReason],
        ['ghidra_match_kind', row.ghidra_match_kind, res.matchKind],
        ['align_verdict', row.align_verdict, res.alignVerdict],
      ];
      for (const [field, stored, computed] of checks) {
        if (stored !== computed) mismatches.push({ key: row.key, field, path, stored, computed });
      }
    }
  }
  return { rows: bundle.functions.length, alignedRows, mismatches };
}

// ── Yield ───────────────────────────────────────────────────────────────────

export type TierCounts = Record<'GOLD' | 'SILVER' | 'BRONZE' | 'none', number>;

export function emptyTierCounts(): TierCounts {
  return { GOLD: 0, SILVER: 0, BRONZE: 0, none: 0 };
}

export function tierSlot(tier: Tier): keyof TierCounts {
  return tier === '' ? 'none' : tier;
}

export interface LevelYield {
  level: Level;
  /** DWARF function rows at this level. */
  functions: number;
  tiers: TierCounts;
  /** Denominator 1: rows eligible for gold at this level. */
  eligible: number;
  /** Numerator 1: GOLD rows inside that denominator. */
  gold: number;
  /** GOLD rows that are not eligible (only possible with gate 1 switched off). */
  goldOutsideDenominator: number;
  yieldEligible: number | null;
  /** Denominator 2: distinct functions eligible at -O0 (fixed across levels). */
  inventory: number;
  /** Inventory functions that still have an eligible row at this level. */
  present: number;
  /** Numerator 2: inventory functions with at least one GOLD row at this level. */
  goldInInventory: number;
  yieldInventory: number | null;
}

/** Stable keys of the functions eligible for gold at -O0. */
export function fixedInventory(rows: readonly JoinedRow[]): Set<string> {
  const inventory = new Set<string>();
  for (const row of rows) {
    if (row.opt === 'O0' && row.eligible_for_gold && row.stable_key !== null) inventory.add(row.stable_key);
  }
  return inventory;
}

/** `tiers[i]` is the tier of `rows[i]` under whatever settings the caller evaluated. */
export function yieldByLevel(rows: readonly JoinedRow[], tiers: readonly Tier[]): LevelYield[] {
  requireSameLength('yieldByLevel', rows, tiers);
  requireKnownLevels(rows);
  const inventory = fixedInventory(rows);

  return LEVELS.map((level) => {
    const out: LevelYield = {
      level,
      functions: 0,
      tiers: emptyTierCounts(),
      eligible: 0,
      gold: 0,
      goldOutsideDenominator: 0,
      yieldEligible: null,
      inventory: inventory.size,
      present: 0,
      goldInInventory: 0,
      yieldInventory: null,
    };
    const present = new Set<string>();
    const goldKeys = new Set<string>();
    rows.forEach((row, i) => {
      if (row.opt !== level) return;
      const tier = tiers[i]!;
      out.functions += 1;
      out.tiers[tierSlot(tier)] += 1;
      if (row.eligible_for_gold) {
        out.eligible += 1;
        if (tier === 'GOLD') out.gold += 1;
        if (row.stable_key !== null && inventory.has(row.stable_key)) {
          present.add(row.stable_key);
          if (tier === 'GOLD') goldKeys.add(row.stable_key);
        }
      } else if (tier === 'GOLD') {
        out.goldOutsideDenominator += 1;
      }
    });
    out.present = present.size;
    out.goldInInventory = goldKeys.size;
    out.yieldEligible = out.eligible > 0 ? out.gold / out.eligible : null;
    out.yieldInventory = out.inventory > 0 ? out.goldInInventory / out.inventory : null;
    return out;
  });
}

export function storedTiers(rows: readonly JoinedRow[]): Tier[] {
  return rows.map((r) => asTier(r.confidence_tier));
}

export interface ProgramSummary {
  testCase: string;
  levels: LevelYield[];
}

export function programSummaries(rows: readonly JoinedRow[], tiers: readonly Tier[]): ProgramSummary[] {
  const byProgram = new Map<string, number[]>();
  rows.forEach((row, i) => {
    let list = byProgram.get(row.test_case);
    if (!list) byProgram.set(row.test_case, (list = []));
    list.push(i);
  });
  return [...byProgram.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([testCase, indices]) => ({
      testCase,
      levels: yieldByLevel(
        indices.map((i) => rows[i]!),
        indices.map((i) => tiers[i]!),
      ),
    }));
}

// ── Gate-failure matrix ─────────────────────────────────────────────────────

export type Scope = 'eligible' | 'all';

function inScope(row: JoinedRow, scope: Scope): boolean {
  return scope === 'all' || row.eligible_for_gold;
}

function zeroGateCounts(): Record<GateId, number> {
  return Object.fromEntries(GATE_IDS.map((id) => [id, 0])) as Record<GateId, number>;
}

export interface GateMatrixLevel {
  level: Level;
  rows: number;
  /** Rows on which no gate fails (switched-off gates included). */
  allPass: number;
  /** Every gate evaluated on its own: rows on which the gate fails. */
  independent: Record<GateId, number>;
  /** Rows on which the gate is the only one that fails. */
  sole: Record<GateId, number>;
  /** The pipeline's view: rows whose first failing enabled gate is this one. */
  firstFailing: Record<GateId, number>;
}

export function gateMatrix(
  rows: readonly JoinedRow[],
  results: readonly GateResult[],
  scope: Scope,
): GateMatrixLevel[] {
  requireSameLength('gateMatrix', rows, results);
  requireKnownLevels(rows);
  return LEVELS.map((level) => {
    const out: GateMatrixLevel = {
      level,
      rows: 0,
      allPass: 0,
      independent: zeroGateCounts(),
      sole: zeroGateCounts(),
      firstFailing: zeroGateCounts(),
    };
    rows.forEach((row, i) => {
      if (row.opt !== level || !inScope(row, scope)) return;
      const res = results[i]!;
      out.rows += 1;
      if (res.failing.length === 0) out.allPass += 1;
      for (const id of res.failing) out.independent[id] += 1;
      if (res.failing.length === 1) out.sole[res.failing[0]!] += 1;
      if (res.rejectReason !== null) out.firstFailing[res.rejectReason] += 1;
    });
    return out;
  });
}

export interface FailurePattern {
  /** The set of gates that fail together, ladder order; empty = all pass. */
  gates: GateId[];
  byLevel: Record<Level, number>;
  total: number;
}

/** Rows grouped by the exact set of gates that fail on them. */
export function failurePatterns(
  rows: readonly JoinedRow[],
  results: readonly GateResult[],
  scope: Scope,
): FailurePattern[] {
  requireSameLength('failurePatterns', rows, results);
  const patterns = new Map<string, FailurePattern>();
  rows.forEach((row, i) => {
    if (!inScope(row, scope)) return;
    const gates = results[i]!.failing;
    const id = gates.join('+');
    let p = patterns.get(id);
    if (!p) {
      p = { gates: [...gates], byLevel: { O0: 0, O1: 0, O2: 0, O3: 0 }, total: 0 };
      patterns.set(id, p);
    }
    p.byLevel[levelOf(row)] += 1;
    p.total += 1;
  });
  // All-pass first, then by ladder position of the gates involved.
  const rank = (p: FailurePattern) => p.gates.map((g) => GATE_IDS.indexOf(g));
  return [...patterns.values()].sort((a, b) => {
    const ra = rank(a);
    const rb = rank(b);
    for (let i = 0; i < Math.max(ra.length, rb.length); i++) {
      const d = (ra[i] ?? -1) - (rb[i] ?? -1);
      if (d !== 0) return d;
    }
    return 0;
  });
}

// ── Tier transitions between two settings ───────────────────────────────────

export interface Transition {
  index: number;
  row: JoinedRow;
  from: Tier;
  to: Tier;
  /** Gates whose effect on this row changed (outcome flipped, or switched on/off while failing). */
  gates: GateId[];
  /**
   * Set when the address-join match kind changed. A tier can move on this
   * alone, with no gate involved: the weak threshold decides BRONZE against
   * no tier, and the strong one SILVER against BRONZE.
   */
  matchKind: readonly [MatchKind, MatchKind] | null;
  /** Set when the recomputed alignment verdict changed. */
  alignVerdict: readonly [string | null, string | null] | null;
  /** True when the tier changed because of the name rule. */
  nameRule: boolean;
}

function blocks(res: GateResult, params: GateParams, id: GateId): boolean {
  return params.enabled[id] && !res.pass[id];
}

/** Rows whose tier differs between a baseline and the current settings. */
export function tierTransitions(
  rows: readonly JoinedRow[],
  baseline: readonly GateResult[],
  baselineParams: GateParams,
  current: readonly GateResult[],
  currentParams: GateParams,
): Transition[] {
  requireSameLength('tierTransitions', rows, baseline, current);
  const out: Transition[] = [];
  rows.forEach((row, index) => {
    const a = baseline[index]!;
    const b = current[index]!;
    if (a.tier === b.tier) return;
    out.push({
      index,
      row,
      from: a.tier,
      to: b.tier,
      gates: GATE_IDS.filter((id) => blocks(a, baselineParams, id) !== blocks(b, currentParams, id)),
      matchKind: a.matchKind !== b.matchKind ? [a.matchKind, b.matchKind] : null,
      alignVerdict: a.alignVerdict !== b.alignVerdict ? [a.alignVerdict, b.alignVerdict] : null,
      nameRule: baselineParams.tierRequiresName !== currentParams.tierRequiresName && row.stable_key === null,
    });
  });
  return out;
}

export interface TransitionGroup {
  from: Tier;
  to: Tier;
  count: number;
}

export function transitionGroups(transitions: readonly Transition[]): TransitionGroup[] {
  const order: Tier[] = ['GOLD', 'SILVER', 'BRONZE', ''];
  const counts = new Map<string, TransitionGroup>();
  for (const t of transitions) {
    const id = `${t.from}>${t.to}`;
    const g = counts.get(id) ?? { from: t.from, to: t.to, count: 0 };
    g.count += 1;
    counts.set(id, g);
  }
  return [...counts.values()].sort(
    (a, b) => order.indexOf(a.from) - order.indexOf(b.from) || order.indexOf(a.to) - order.indexOf(b.to),
  );
}

// ── Functions across levels ─────────────────────────────────────────────────

export interface FunctionIdentity {
  /** stable_key, or `row:<key>` for a row that has no name. */
  id: string;
  testCase: string;
  name: string | null;
  declFile: string | null;
  declLine: number | null;
  /** Indices into bundle.functions, per level. Several per level are possible. */
  rows: Record<Level, number[]>;
  /** At least one row has an address range (the function exists as code somewhere). */
  hasCode: boolean;
  everEligible: boolean;
}

/** Group a program's rows into functions followed by stable key. */
export function functionIdentities(rows: readonly JoinedRow[], testCase: string): FunctionIdentity[] {
  const byId = new Map<string, FunctionIdentity>();
  rows.forEach((row, index) => {
    if (row.test_case !== testCase) return;
    const id = row.stable_key ?? `row:${row.key}`;
    let fn = byId.get(id);
    if (!fn) {
      fn = {
        id,
        testCase,
        name: row.dwarf_function_name,
        declFile: row.decl_file,
        declLine: row.decl_line,
        rows: { O0: [], O1: [], O2: [], O3: [] },
        hasCode: false,
        everEligible: false,
      };
      byId.set(id, fn);
    }
    fn.rows[levelOf(row)].push(index);
    if (row.dwarf_total_range_bytes > 0) fn.hasCode = true;
    if (row.eligible_for_gold) fn.everEligible = true;
  });
  return [...byId.values()].sort(
    (a, b) =>
      (a.name ?? '￿').localeCompare(b.name ?? '￿') ||
      (a.declFile ?? '').localeCompare(b.declFile ?? '') ||
      (a.declLine ?? 0) - (b.declLine ?? 0) ||
      a.id.localeCompare(b.id),
  );
}

export function formatPercent(value: number | null, digits = 1): string {
  return value === null ? '–' : `${(value * 100).toFixed(digits)} %`;
}

// ── Threshold margins ───────────────────────────────────────────────────────

/** The two thresholds that compare a stored ratio with a limit (`ratio >= threshold` passes). */
export type RatioThresholdKey = 'alignRatioMin' | 'strongOverlap';

export interface MarginEnd {
  /** The ratio at which the nearest tier change happens. */
  at: number;
  /** Rows whose tier changes there. */
  rows: number;
}

/**
 * The interval around the current setting in which no tier changes:
 * (below.at, above.at]. A null end means no tier changes all the way to that
 * end of the threshold's range (0 below, 1 above).
 */
export interface ThresholdMargin {
  key: RatioThresholdKey;
  value: number;
  /** Largest row ratio below the setting at which moving the threshold down to it changes a tier. */
  below: MarginEnd | null;
  /** Smallest row ratio at or above the setting past which moving the threshold up changes a tier. */
  above: MarginEnd | null;
}

function ratioOf(row: JoinedRow, key: RatioThresholdKey): number | null {
  return key === 'alignRatioMin' ? row.align_overlap_ratio : row.pc_overlap_ratio;
}

/** The smallest double above v (for v >= 0; a little more than one ulp is enough). */
function justAbove(v: number): number {
  return v + Math.max(Math.abs(v) * 2 * Number.EPSILON, Number.MIN_VALUE);
}

/**
 * Each row's tier depends on a ratio threshold only through `ratio >= threshold`,
 * so it can change only at that row's own ratio: passing at threshold <= ratio,
 * failing just above it. With every other setting held, a row flips at its ratio
 * when the tier at the threshold's new position differs from the tier now.
 * Rows without a ratio never flip.
 */
export function thresholdMargin(bundle: Bundle, params: GateParams, key: RatioThresholdKey): ThresholdMargin {
  const current = params[key];
  let below: MarginEnd | null = null;
  let above: MarginEnd | null = null;
  for (const row of bundle.functions) {
    const v = ratioOf(row, key);
    if (v === null || !Number.isFinite(v)) continue;
    const entry = bundle.alignment[row.key];
    const candidates = entry?.kind === 'pair' ? entry.candidates : null;
    const tierAt = (t: number) => evaluateRow(row, candidates, { ...params, [key]: t }).tier;
    const now = tierAt(current);
    if (v < current) {
      if (tierAt(v) === now) continue;
      if (below === null || v > below.at) below = { at: v, rows: 1 };
      else if (v === below.at) below.rows += 1;
    } else if (v < 1) {
      if (tierAt(justAbove(v)) === now) continue;
      if (above === null || v < above.at) above = { at: v, rows: 1 };
      else if (v === above.at) above.rows += 1;
    }
  }
  return { key, value: current, below, above };
}

// ── Gate 5 and size ─────────────────────────────────────────────────────────

export interface StrongJoinSizes {
  /** Rows on which gate 5 is the only failing gate. */
  alone: number;
  aloneMinBytes: number | null;
  aloneMaxBytes: number | null;
  /** Rows that pass gate 5, and the smallest `dwarf_total_range_bytes` among them. */
  passing: number;
  passingMinBytes: number | null;
  /**
   * Of the `alone` rows, how many are shorter than the smallest passing row.
   * When this is nearly all of them, the gate separates rows by size.
   */
  aloneShorterThanPassing: number;
}

export function strongJoinSizes(
  rows: readonly JoinedRow[],
  results: readonly GateResult[],
  scope: Scope,
): StrongJoinSizes {
  requireSameLength('strongJoinSizes', rows, results);
  const out: StrongJoinSizes = {
    alone: 0, aloneMinBytes: null, aloneMaxBytes: null, passing: 0, passingMinBytes: null, aloneShorterThanPassing: 0,
  };
  const aloneBytes: number[] = [];
  rows.forEach((row, i) => {
    if (!inScope(row, scope)) return;
    const res = results[i]!;
    const bytes = row.dwarf_total_range_bytes;
    if (res.failing.length === 1 && res.failing[0] === 'NOT_JOINED_STRONG') {
      out.alone += 1;
      aloneBytes.push(bytes);
      out.aloneMinBytes = out.aloneMinBytes === null ? bytes : Math.min(out.aloneMinBytes, bytes);
      out.aloneMaxBytes = out.aloneMaxBytes === null ? bytes : Math.max(out.aloneMaxBytes, bytes);
    }
    if (res.pass.NOT_JOINED_STRONG) {
      out.passing += 1;
      out.passingMinBytes = out.passingMinBytes === null ? bytes : Math.min(out.passingMinBytes, bytes);
    }
  });
  const smallestPassing = out.passingMinBytes;
  if (smallestPassing !== null) out.aloneShorterThanPassing = aloneBytes.filter((b) => b < smallestPassing).length;
  return out;
}
