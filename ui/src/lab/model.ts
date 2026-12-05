// The lab's what-if model: stored per-function gate inputs, the gate engine, and yield.
// Everything here is a recount of stored measurements; nothing re-runs the pipeline.
import { LEVELS, type Level } from './bundle.ts';
// (Level is the type of a C row's optimisation level; yields carry it as a plain label)
import { GATES, GATE_IDS, evaluateRow, publishedParams, type GateId, type GateInput, type GateParams, type GateResult } from './gates.ts';

export interface LabRow extends GateInput {
  key: string;
  stable_key: string | null;
  test_case: string;
  opt: Level;
  pc_overlap_bytes: number | null;
  ghidra_match_kind: string;
  is_high_confidence: boolean;
  hc_reject_reason: string | null;
  confidence_tier: string | null;
}

export interface LabDataset {
  label: string;
  tier_requires_name: boolean;
  rows: LabRow[];
}

/** Which function records the board shows: the 15 C programs, or one of the two Windows builds. */
export type SetId = 'c' | 'openttd' | 'godot';
export const SET_IDS: SetId[] = ['c', 'openttd', 'godot'];
export type BuildId = Exclude<SetId, 'c'>;

/** Which measurements the gates read, for the C programs. */
export type DataChoice = 'published' | 'byte' | 'corrected';
export const DATA_CHOICES: DataChoice[] = ['published', 'byte', 'corrected'];
/** The same choice for a Windows build: which reading of the source step the gates get. */
export type Reading = 'main' | 'selection' | 'as_written';
export const READINGS: Reading[] = ['main', 'selection', 'as_written'];
/** The choices of a set, the one it ran with first. */
export const choicesOf = (set: SetId): readonly (DataChoice | Reading)[] => (set === 'c' ? DATA_CHOICES : READINGS);

export const PUBLISHED_STRONG = 0.9;

export interface Setting {
  set: SetId;
  data: DataChoice | Reading;
  /** stage 5 strong-join threshold */
  strong: number;
  /** gates switched off */
  off: GateId[];
}

/** The setting a set's stored results were made with. */
export const publishedSetting = (set: SetId = 'c'): Setting => ({ set, data: choicesOf(set)[0]!, strong: PUBLISHED_STRONG, off: [] });
export const isPublished = (s: Setting) => s.data === choicesOf(s.set)[0] && s.strong === PUBLISHED_STRONG && s.off.length === 0;

/**
 * The published join lost the last byte of every function, so its overlap is (N-1)/N.
 * This puts the byte back on the stored record: a simulation, not a re-run of the join.
 */
export function restoreByte(row: LabRow): LabRow {
  const n = row.dwarf_total_range_bytes;
  if (!(n > 0)) return row;
  return { ...row, pc_overlap_ratio: Math.min(1, ((row.pc_overlap_bytes ?? 0) + 1) / n) };
}

export function paramsFor(setting: Setting, tierRequiresName: boolean): GateParams {
  const p = publishedParams({ tierRequiresName });
  const enabled = { ...p.enabled };
  for (const id of setting.off) enabled[id] = false;
  return { ...p, strongOverlap: setting.strong, enabled };
}

export interface LevelYield {
  /** an optimisation level for the C programs; for a Windows build, where the functions come from */
  level: string;
  /** functions the yield is a share of: eligible ones for the C programs, ones with source lines for a build */
  eligible: number;
  /** of these, the ones that pass every enabled gate */
  pass: number;
}

export interface Evaluation {
  rows: LabRow[];
  results: GateResult[];
  yields: LevelYield[];
  /** eligible functions each gate is the first to stop, all levels together */
  stoppedBy: Record<GateId, number>;
  eligible: number;
  /** eligible functions shorter than ten bytes, and how many of them pass */
  small: { eligible: number; pass: number };
}

export function evaluate(published: LabDataset, corrected: LabDataset, setting: Setting): Evaluation {
  const ds = setting.data === 'corrected' ? corrected : published;
  const rows = setting.data === 'byte' ? ds.rows.map(restoreByte) : ds.rows;
  const params = paramsFor(setting, ds.tier_requires_name);
  // the stored alignment verdict is used as is (null candidates): these games do not move stage 3
  const results = rows.map((r) => evaluateRow(r, null, params));

  const yields: LevelYield[] = LEVELS.map((level) => ({ level, eligible: 0, pass: 0 }));
  const stoppedBy = Object.fromEntries(GATE_IDS.map((id) => [id, 0])) as Record<GateId, number>;
  const small = { eligible: 0, pass: 0 };
  let eligible = 0;
  rows.forEach((row, i) => {
    if (!row.eligible_for_gold) return;
    const res = results[i]!;
    const y = yields[LEVELS.indexOf(row.opt)];
    if (!y) return;
    eligible += 1;
    y.eligible += 1;
    const gold = res.tier === 'GOLD';
    if (gold) y.pass += 1;
    if (res.rejectReason) stoppedBy[res.rejectReason] += 1;
    if (row.dwarf_total_range_bytes > 0 && row.dwarf_total_range_bytes < 10) {
      small.eligible += 1;
      if (gold) small.pass += 1;
    }
  });
  return { rows, results, yields, stoppedBy, eligible, small };
}

// ---------------------------------------------------------------------------
// The two Windows builds. Their function records are too many to ship (Godot has 876,677), and the
// gates only read a few facts about each. So the export groups the records by those facts and ships
// the counts. Each group is turned back into one row for the engine above, which is left unchanged.

/** [yield group, flags, overlap bin, records] */
export type BuildClass = [number, number, number, number];
export interface BuildReading {
  classes: BuildClass[];
  /** what the chain stored, summed; the engine is held to these */
  stored: { base: Record<string, number>; gold: Record<string, number>; stopped: Record<GateId, number>; tiers: Record<string, number> };
}
export interface BuildDataset {
  key: BuildId;
  label: string;
  build: string;
  own_label: string;
  records: number;
  groups: string[];
  readings: Record<Reading, BuildReading>;
}

const F = { base: 1, eligible: 2, accept: 4, match: 8, unique: 16, ratioOk: 32, noise: 64, cfgLow: 128, fatal: 256, small: 512 };

/** One row that the gates treat exactly like every record of the group. */
export function classRow(flags: number, bin: number): GateInput {
  return {
    dwarf_oracle_verdict: flags & F.accept ? 'ACCEPT' : 'WARN',
    align_verdict: flags & F.match ? 'MATCH' : 'NO_MATCH',
    align_n_candidates: flags & F.unique ? 1 : null,
    align_overlap_ratio: flags & F.ratioOk ? 1 : 0,
    // the largest threshold step the records reach; 0 for records no threshold lets through
    pc_overlap_ratio: bin / 100,
    n_near_ties: 0,
    dwarf_total_range_bytes: flags & F.small ? 5 : 100,
    is_external_block: false,
    is_thunk: (flags & F.noise) !== 0,
    is_aux_function: false,
    is_import_proxy: false,
    cfg_completeness: flags & F.cfgLow ? 'LOW' : 'HIGH',
    warning_tags: flags & F.fatal ? ['UNRESOLVED_INDIRECT_JUMP'] : [],
    eligible_for_gold: (flags & F.eligible) !== 0,
    dwarf_function_name: 'x',
  };
}

export function evaluateBuild(ds: BuildDataset, setting: Setting): Evaluation {
  const reading = ds.readings[(READINGS as string[]).includes(setting.data) ? (setting.data as Reading) : 'main'];
  const params = paramsFor(setting, false);
  const yields: LevelYield[] = ds.groups.map((level) => ({ level, eligible: 0, pass: 0 }));
  const stoppedBy = Object.fromEntries(GATE_IDS.map((id) => [id, 0])) as Record<GateId, number>;
  const small = { eligible: 0, pass: 0 };
  let eligible = 0;
  for (const [group, flags, bin, n] of reading.classes) {
    if (!(flags & F.base)) continue;
    const res = evaluateRow(classRow(flags, bin), null, params);
    const y = yields[group]!;
    const gold = res.tier === 'GOLD';
    eligible += n;
    y.eligible += n;
    if (gold) y.pass += n;
    if (res.rejectReason) stoppedBy[res.rejectReason] += n;
    if (flags & F.small) {
      small.eligible += n;
      if (gold) small.pass += n;
    }
  }
  return { rows: [], results: [], yields, stoppedBy, eligible, small };
}

/** Yield at every level for a range of strong-join thresholds, everything else as in `setting`. */
export function thresholdCurve(published: LabDataset, corrected: LabDataset, setting: Setting, thresholds: number[]): LevelYield[][] {
  return thresholds.map((t) => evaluate(published, corrected, { ...setting, strong: t }).yields);
}

/** What gate 5 gets to look at: the eligible functions that passed gates 1 to 4, by their overlap. */
export interface Gate5Reach {
  reach: number;
  /** the debug range lies wholly inside the function Ghidra found */
  whole: number;
  /** exactly one byte of the range is missing */
  oneShort: number;
  /** everything else */
  rest: { name: string; program: string; opt: Level; ratio: number }[];
}

export function gate5Reach(published: LabDataset, corrected: LabDataset, data: DataChoice): Gate5Reach {
  const ev = evaluate(published, corrected, { ...publishedSetting(), data });
  const earlier = new Set<GateId>(GATES.filter((g) => g.n < 5).map((g) => g.id));
  const out: Gate5Reach = { reach: 0, whole: 0, oneShort: 0, rest: [] };
  ev.rows.forEach((row, i) => {
    if (!row.eligible_for_gold) return;
    const stopped = ev.results[i]!.rejectReason;
    if (stopped && earlier.has(stopped)) return;
    out.reach += 1;
    const ratio = row.pc_overlap_ratio ?? 0;
    if (ratio >= 1) out.whole += 1;
    else if (row.pc_overlap_bytes === row.dwarf_total_range_bytes - 1) out.oneShort += 1;
    else {
      const name = (row as { dwarf_function_name?: string | null }).dwarf_function_name ?? row.key;
      out.rest.push({ name, program: row.test_case, opt: row.opt, ratio });
    }
  });
  return out;
}
