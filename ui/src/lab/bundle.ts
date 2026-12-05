// The few pieces of the old lab app's bundle schema that the gate engine needs.
// gates.ts next to this file is that app's src/core/gates.ts, copied unchanged.

export const LEVELS = ['O0', 'O1', 'O2', 'O3'] as const;
export type Level = (typeof LEVELS)[number];

export type Tier = 'GOLD' | 'SILVER' | 'BRONZE' | '';

export interface AlignmentCandidate {
  ts_func_id: string;
  tu_path: string;
  function_name: string | null;
  context_hash: string;
  overlap_count: number;
  overlap_ratio: number;
  gap_count: number;
}

export function hasGroundTruthName(name: string | null | undefined): boolean {
  return (name ?? '').trim() !== '';
}
