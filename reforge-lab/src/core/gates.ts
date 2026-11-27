/**
 * REFORGE gate logic and tier assignment — one pure module, no IO, no state.
 *
 * Mirrors, line for line where it matters, the pipeline's Python:
 *
 *   stage 5  workers/join_oracles_to_ghidra_decompile/policy/verdict.py
 *              classify_match_kind, is_high_confidence
 *            workers/join_oracles_to_ghidra_decompile/core/diagnostics.py
 *              _assign_confidence_tier
 *            workers/join_oracles_to_ghidra_decompile/policy/profile.py
 *              thresholds, fatal warnings
 *   stage 3  workers/join_dwarf_ts/core/candidate.py
 *              select_best, detect_header_replication
 *            workers/join_dwarf_ts/core/join.py
 *              final verdict (MATCH / AMBIGUOUS / NO_MATCH)
 *
 * Every constant the Python hard-codes is a parameter here. With
 * `publishedParams()` the module must reproduce the stored
 * `confidence_tier`, `is_high_confidence`, `hc_reject_reason`,
 * `ghidra_match_kind` and `align_verdict` of every row; tests/parity.test.ts
 * holds it to that.
 *
 * What is NOT recomputed, because the inputs are not in the artifacts:
 *   - pc_overlap_ratio and n_near_ties (the address join's candidate list is
 *     not stored), so the address join's near-tie epsilon is not a parameter;
 *   - eligible_for_gold (decided before the join from the oracle verdict, the
 *     address range and the aux-name list);
 *   - the alignment candidates themselves and their overlap ratios.
 */

import type { AlignmentCandidate, Tier } from './bundle.ts';
import { hasGroundTruthName } from './bundle.ts';

// ── Gates ───────────────────────────────────────────────────────────────────

/** The eight gates in ladder order. `id` is the pipeline's reject reason. */
export const GATES = [
  { id: 'ORACLE_NOT_ACCEPT', n: 1, label: 'Oracle ACCEPT', test: 'dwarf_oracle_verdict = ACCEPT' },
  { id: 'ALIGN_NOT_MATCH', n: 2, label: 'Alignment MATCH', test: 'align_verdict = MATCH' },
  { id: 'ALIGN_NOT_UNIQUE', n: 3, label: 'Single candidate', test: 'align_n_candidates ≤ max' },
  { id: 'ALIGN_RATIO_LOW', n: 4, label: 'Overlap ratio', test: 'align_overlap_ratio ≥ min' },
  { id: 'NOT_JOINED_STRONG', n: 5, label: 'Strong address join', test: 'match kind = JOINED_STRONG' },
  { id: 'IS_NOISE_FUNCTION', n: 6, label: 'Not noise', test: 'not external / thunk / aux / import proxy' },
  { id: 'CFG_LOW', n: 7, label: 'CFG not LOW', test: 'cfg_completeness ≠ LOW' },
  { id: 'FATAL_WARNING', n: 8, label: 'No fatal warning', test: 'no fatal decompiler warning' },
] as const;

export type GateId = (typeof GATES)[number]['id'];
export const GATE_IDS: readonly GateId[] = GATES.map((g) => g.id);

export type MatchKind = 'JOINED_STRONG' | 'JOINED_WEAK' | 'MULTI_MATCH' | 'NO_MATCH' | 'NO_RANGE';
export type AlignVerdict = 'MATCH' | 'AMBIGUOUS' | 'NO_MATCH';

// ── Parameters ──────────────────────────────────────────────────────────────

export interface GateParams {
  /** Stage 3 `overlap_threshold`: minimum best-candidate ratio for MATCH. */
  alignMatchThreshold: number;
  /** Stage 3 `epsilon`: candidates this close to the best are near-ties. */
  alignNearTieEpsilon: number;
  /** Stage 3 `min_overlap_lines`. */
  alignMinOverlapLines: number;
  /** Gate 3. The Python tests `align_n_candidates != 1`; that is max = 1. */
  maxAlignCandidates: number;
  /** Gate 4: minimum `align_overlap_ratio` (hard-coded 0.95 in verdict.py). */
  alignRatioMin: number;
  /** Stage 5 `strong_overlap_threshold`. */
  strongOverlap: number;
  /** Stage 5 `weak_overlap_threshold`. */
  weakOverlap: number;
  /** Gate 8: `fatal_warnings` of the profile. */
  fatalWarnings: readonly string[];
  /** A switched-off gate is skipped by the ladder; it is still evaluated. */
  enabled: Readonly<Record<GateId, boolean>>;
  /** Joiner v1.3 rule: no tier without a ground-truth name. */
  tierRequiresName: boolean;
}

export const PUBLISHED_FATAL_WARNINGS: readonly string[] = [
  'DECOMPILE_TIMEOUT',
  'UNRESOLVED_INDIRECT_JUMP',
];

function allGatesEnabled(): Record<GateId, boolean> {
  return {
    ORACLE_NOT_ACCEPT: true,
    ALIGN_NOT_MATCH: true,
    ALIGN_NOT_UNIQUE: true,
    ALIGN_RATIO_LOW: true,
    NOT_JOINED_STRONG: true,
    IS_NOISE_FUNCTION: true,
    CFG_LOW: true,
    FATAL_WARNING: true,
  };
}

/**
 * The values the pipeline ran with. `tierRequiresName` is the one that
 * differs between joiner versions (false for v1.2, true for v1.3).
 */
export function publishedParams(policy: { tierRequiresName: boolean }): GateParams {
  return {
    alignMatchThreshold: 0.7,
    alignNearTieEpsilon: 0.02,
    alignMinOverlapLines: 1,
    maxAlignCandidates: 1,
    alignRatioMin: 0.95,
    strongOverlap: 0.9,
    weakOverlap: 0.3,
    fatalWarnings: PUBLISHED_FATAL_WARNINGS,
    enabled: allGatesEnabled(),
    tierRequiresName: policy.tierRequiresName,
  };
}

// ── Stage 3: alignment verdict from the stored candidate list ───────────────

export interface AlignVerdictDetail {
  verdict: AlignVerdict;
  nearTies: number;
  lowOverlap: boolean;
  headerReplication: boolean;
}

type CandidateForVerdict = Pick<
  AlignmentCandidate,
  'overlap_count' | 'overlap_ratio' | 'context_hash' | 'tu_path'
>;

/**
 * select_best + detect_header_replication + the verdict block of run_join.
 * `candidates` must be in stage-3 order (best first), which is how
 * alignment_pairs.json stores them.
 */
export function recomputeAlignVerdict(
  candidates: readonly CandidateForVerdict[],
  params: Pick<GateParams, 'alignMatchThreshold' | 'alignNearTieEpsilon' | 'alignMinOverlapLines'>,
): AlignVerdictDetail {
  const best = candidates[0];
  if (best === undefined || best.overlap_count < params.alignMinOverlapLines) {
    // NO_CANDIDATES
    return { verdict: 'NO_MATCH', nearTies: 0, lowOverlap: false, headerReplication: false };
  }
  const lowOverlap = best.overlap_ratio < params.alignMatchThreshold;
  const nearTies = candidates
    .slice(1)
    .filter((c) => Math.abs(c.overlap_ratio - best.overlap_ratio) <= params.alignNearTieEpsilon);
  const headerReplication = nearTies.some(
    (t) => t.context_hash === best.context_hash && t.tu_path !== best.tu_path,
  );

  let verdict: AlignVerdict;
  if (headerReplication || (nearTies.length > 0 && !lowOverlap)) verdict = 'AMBIGUOUS';
  else if (lowOverlap) verdict = 'NO_MATCH';
  else verdict = 'MATCH';
  return { verdict, nearTies: nearTies.length, lowOverlap, headerReplication };
}

// ── Stage 5: address-join match kind ────────────────────────────────────────

export function classifyMatchKind(
  pcOverlapRatio: number,
  nNearTies: number,
  hasRange: boolean,
  strongThreshold: number,
  weakThreshold: number,
): MatchKind {
  if (!hasRange) return 'NO_RANGE';
  if (pcOverlapRatio <= 0) return 'NO_MATCH';
  if (nNearTies >= 1) return 'MULTI_MATCH';
  if (pcOverlapRatio >= strongThreshold) return 'JOINED_STRONG';
  if (pcOverlapRatio >= weakThreshold) return 'JOINED_WEAK';
  return 'NO_MATCH';
}

// ── Stage 5: tier ───────────────────────────────────────────────────────────

export function assignTier(
  isHighConfidence: boolean,
  matchKind: MatchKind,
  eligibleForGold: boolean,
  hasName: boolean,
  tierRequiresName: boolean,
): Tier {
  if (tierRequiresName && !hasName) return '';
  if (isHighConfidence) return 'GOLD';
  if (matchKind === 'JOINED_STRONG' && eligibleForGold) return 'SILVER';
  if (matchKind === 'JOINED_STRONG' || matchKind === 'JOINED_WEAK') return 'BRONZE';
  return '';
}

// ── One row through all gates ───────────────────────────────────────────────

/** The stored fields the gates read. A JoinedRow satisfies this. */
export interface GateInput {
  dwarf_oracle_verdict: string;
  align_verdict: string | null;
  align_n_candidates: number | null;
  align_overlap_ratio: number | null;
  pc_overlap_ratio: number;
  n_near_ties: number;
  dwarf_total_range_bytes: number;
  is_external_block: boolean;
  is_thunk: boolean;
  is_aux_function: boolean;
  is_import_proxy: boolean;
  cfg_completeness: string | null;
  warning_tags: readonly string[];
  eligible_for_gold: boolean;
  dwarf_function_name: string | null;
}

export interface GateResult {
  /** Verdict the gates saw: recomputed from candidates, or the stored one. */
  alignVerdict: string | null;
  matchKind: MatchKind;
  /** Each gate on its own, whatever the others say and whether or not it is enabled. */
  pass: Readonly<Record<GateId, boolean>>;
  /** Gates that fail on their own, ladder order. Includes switched-off gates. */
  failing: readonly GateId[];
  /** First failing enabled gate: what the pipeline logs as hc_reject_reason. */
  rejectReason: GateId | null;
  isHighConfidence: boolean;
  tier: Tier;
}

/**
 * Evaluate one row.
 *
 * `candidates`: the row's stage-3 candidate list. When given, the alignment
 * verdict is recomputed from it with the stage-3 parameters; when null (a
 * function stage 3 never aligned, or a caller that wants the stored verdict)
 * `row.align_verdict` is used as is.
 */
export function evaluateRow(
  row: GateInput,
  candidates: readonly CandidateForVerdict[] | null,
  params: GateParams,
): GateResult {
  const alignVerdict =
    candidates === null ? row.align_verdict : recomputeAlignVerdict(candidates, params).verdict;

  // function_table.py: has_range = len(ranges) > 0 and total_bytes > 0
  const hasRange = row.dwarf_total_range_bytes > 0;
  const matchKind = classifyMatchKind(
    row.pc_overlap_ratio,
    row.n_near_ties,
    hasRange,
    params.strongOverlap,
    params.weakOverlap,
  );

  const n = row.align_n_candidates;
  const ratio = row.align_overlap_ratio;
  const pass: Record<GateId, boolean> = {
    ORACLE_NOT_ACCEPT: row.dwarf_oracle_verdict === 'ACCEPT',
    ALIGN_NOT_MATCH: alignVerdict === 'MATCH',
    ALIGN_NOT_UNIQUE: n !== null && n >= 1 && n <= params.maxAlignCandidates,
    ALIGN_RATIO_LOW: ratio !== null && ratio >= params.alignRatioMin,
    NOT_JOINED_STRONG: matchKind === 'JOINED_STRONG',
    IS_NOISE_FUNCTION: !(
      row.is_external_block ||
      row.is_thunk ||
      row.is_aux_function ||
      row.is_import_proxy
    ),
    CFG_LOW: row.cfg_completeness !== 'LOW',
    FATAL_WARNING: !row.warning_tags.some((w) => params.fatalWarnings.includes(w)),
  };

  const failing = GATE_IDS.filter((id) => !pass[id]);
  const rejectReason = failing.find((id) => params.enabled[id]) ?? null;
  const isHighConfidence = rejectReason === null;
  const tier = assignTier(
    isHighConfidence,
    matchKind,
    row.eligible_for_gold,
    hasGroundTruthName(row.dwarf_function_name),
    params.tierRequiresName,
  );

  return { alignVerdict, matchKind, pass, failing, rejectReason, isHighConfidence, tier };
}
