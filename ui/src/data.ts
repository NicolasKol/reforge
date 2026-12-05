// Domain model over the snapshot. The stored grades are read and summed in rows.ts (as SQL in DuckDB in the normal build).
import { loadRows, type Row } from "./rows";

export type ToolId = "matcher" | "bindiff" | "vt";
export const TOOL_IDS: ToolId[] = ["matcher", "bindiff", "vt"];
export const TOOL_NAME: Record<ToolId, string> = {
  matcher: "FuncMatch_msvc",
  bindiff: "BinDiff",
  vt: "Version Tracking",
};

export type OriginGroup = "own" | "compiler" | "library" | "all";
export const ORIGIN_GROUPS: OriginGroup[] = ["own", "compiler", "library", "all"];
export const ORIGIN_NAME: Record<OriginGroup, string> = {
  own: "OpenTTD's own",
  compiler: "compiler-generated",
  library: "libraries and runtime",
  all: "all functions",
};

/** What each matcher step pairs on (TOOL_LOOP.md, goal 1 matcher). */
export const STEP_RULE: Record<string, string> = {
  V: "Same class name and virtual-function slot, unique on both sides. MSVC keeps class names in the binary for run-time type information, so they survive stripping.",
  H: "Same masked code hash, unique on both sides, at least six instructions.",
  S: "Same non-empty set of strings, unique on both sides.",
  T: "A string that exactly one function references on each side.",
  G: "Same set of vtable references, unique on both sides.",
  I: "Same set of imports, unique on both sides.",
  C: "Propagation through the call graph from functions already paired.",
  D: "Propagation through shared data objects, then the call graph again.",
  F: "Fuzzy match of masked instruction 3-grams, mutual best, score at least 0.6.",
  O: "Address order: runs of unpaired functions between two kept pairs, paired in sequence.",
};

export interface Grade {
  right: number;
  wrong: number;
  nocp: number;
}

export interface StepRow extends Grade {
  tool: ToolId;
  key: string;
  label: string;
  ord: number;
}

export interface ToolTotal extends Grade {
  tool: ToolId;
  /** distinct functions of the denominator paired right (the grader's count) */
  pairedRight: number;
}

export interface Coverage {
  tool: ToolId;
  group: OriginGroup;
  functions: number;
  pairedRight: number;
}

export interface ToolMeta {
  tool: ToolId;
  config: string;
  consultation: string;
}

/** Facts about one experiment's runs that are not grades of pairs. */
export interface Story {
  /** function starts in the newer build */
  starts: number;
  ghidraListed: number;
  /** graded for one build only; null where Ghidra's list was not graded */
  ghidraRight: number | null;
  ghidraInside: number | null;
  /** jump stubs in the list: real starts, but not counted as functions */
  ghidraThunk: number | null;
  /** entries the grader gave no grade */
  ghidraOther: number | null;
  ghidraCons: string | null;
  matcherListed: number;
  matcherRight: number | null;
  matcherInside: number | null;
  matcherThunk: number | null;
  matcherOther: number | null;
  matcherInvCons: string | null;
  analysisOldS: number;
  analysisNewS: number;
  bindiffS: number;
  vtS: number;
  vtHeapGb: number;
  vtDefaultOom: boolean;
  vtDefaultS: number;
  matcherS: number;
  matcherSSource: string;
  /** the matcher without its last step */
  noOrder: ToolTotal;
  noOrderCons: string;
}

export interface PairData {
  pair: string;
  name: string;
  older: string;
  newer: string;
  settings: string;
  /** functions of the newer build that have a counterpart by name in the older build */
  functions: number;
  tools: Record<ToolId, ToolMeta>;
  steps: Record<ToolId, StepRow[]>;
  totals: Record<ToolId, ToolTotal>;
  coverage: Coverage[];
  story: Story;
}

/** One tool on the second project (Godot). A tool that did not finish has a status and a note, no grades. */
export interface GodotRow extends Grade {
  key: string;
  label: string;
  cons: string | null;
  graded: boolean;
  functions: number;
  pairedRight: number;
  ownFunctions: number;
  ownRight: number;
  cgFunctions: number;
  cgRight: number;
  note: string | null;
}

export interface GodotRun {
  bindiffS: number;
  bindiffShippedS: number;
  vtStoppedS: number;
  analysisOldS: number;
  analysisNewS: number;
  matcherRustS: number;
  matcherPyLoS: number;
  matcherPyHiS: number;
  extractOldS: number;
  extractNewS: number;
  topWrongStep: string;
  topWrong: number;
  breakdownWrong: number;
}

/** BinDiff's grades on one run, with the functions it pairs right by origin. */
export interface SeededBinDiff extends Grade {
  functions: number;
  paired_right: number;
  own_functions: number;
  own_right: number;
  cg_functions: number;
  cg_right: number;
}

/** The seeded configuration: Ghidra handed the matcher's function starts. One pair, beside the plain run. */
export interface Seeded {
  pair: string;
  starts: number;
  plain: { ghidra_right: number; bindiff: SeededBinDiff; top_wrong: number };
  seeded: {
    ghidra_right: number;
    seeds: number;
    seeds_not_starts: number;
    bindiff: SeededBinDiff;
    top: Grade;
  };
  vt: { out_of_memory: boolean; heap_gb: number; wall_s: number };
  second_pair: { label: string; bindiff: string; vt: string };
  matcher: Grade;
}

export interface Base {
  pairs: PairData[];
  byPair: Map<string, PairData>;
  godot: { rows: GodotRow[]; run: GodotRun };
  seeded: Seeded;
}

const num = (v: unknown) => (v == null ? 0 : Number(v));
const numOrNull = (v: unknown) => (v == null ? null : Number(v));
const str = (v: unknown) => (v == null ? "" : String(v));
const isTool = (v: unknown): v is ToolId => TOOL_IDS.includes(v as ToolId);

export const decided = (g: Grade) => g.right + g.wrong;
export const graded = (g: Grade) => g.right + g.wrong + g.nocp;

export async function loadBase(): Promise<Base> {
  const { pairs, tools, steps, totals, coverage, story, godot, godotRun } = await loadRows();

  const byPair = new Map<string, PairData>();
  const list: PairData[] = [];
  const storyOf = new Map(story.map((r) => [str(r.pair), r] as const));
  for (const r of pairs) {
    const s = storyOf.get(str(r.pair));
    if (!s) throw new Error(`${str(r.pair)}: no story facts in the snapshot`);
    const d: PairData = {
      pair: str(r.pair), name: str(r.name), older: str(r.older), newer: str(r.newer),
      settings: str(r.settings), functions: num(r.functions),
      tools: {} as Record<ToolId, ToolMeta>,
      steps: { matcher: [], bindiff: [], vt: [] },
      totals: {} as Record<ToolId, ToolTotal>,
      coverage: [],
      story: {
        starts: num(s.starts),
        ghidraListed: num(s.ghidra_listed),
        ghidraRight: numOrNull(s.ghidra_right),
        ghidraInside: numOrNull(s.ghidra_inside),
        ghidraThunk: numOrNull(s.ghidra_thunk),
        ghidraOther: numOrNull(s.ghidra_other),
        ghidraCons: s.ghidra_cons == null ? null : str(s.ghidra_cons),
        matcherListed: num(s.matcher_listed),
        matcherRight: numOrNull(s.matcher_right),
        matcherInside: numOrNull(s.matcher_inside),
        matcherThunk: numOrNull(s.matcher_thunk),
        matcherOther: numOrNull(s.matcher_other),
        matcherInvCons: s.matcher_inv_cons == null ? null : str(s.matcher_inv_cons),
        analysisOldS: num(s.analysis_old_s),
        analysisNewS: num(s.analysis_new_s),
        bindiffS: num(s.bindiff_s),
        vtS: num(s.vt_s),
        vtHeapGb: num(s.vt_heap_gb),
        vtDefaultOom: num(s.vt_default_oom) === 1,
        vtDefaultS: num(s.vt_default_s),
        matcherS: num(s.matcher_s),
        matcherSSource: str(s.matcher_s_source),
        noOrder: { tool: "matcher", right: num(s.noo_right), wrong: num(s.noo_wrong), nocp: num(s.noo_nocp), pairedRight: num(s.noo_paired_right) },
        noOrderCons: str(s.noo_cons),
      },
    };
    byPair.set(d.pair, d);
    list.push(d);
  }
  const pd = (r: Row) => {
    const d = byPair.get(str(r.pair));
    if (!d) throw new Error(`unknown pair ${str(r.pair)}`);
    return d;
  };
  for (const r of tools) {
    if (isTool(r.tool)) pd(r).tools[r.tool] = { tool: r.tool, config: str(r.config), consultation: str(r.consultation) };
  }
  for (const r of steps) {
    if (!isTool(r.tool)) continue;
    pd(r).steps[r.tool].push({
      tool: r.tool, key: str(r.key), label: str(r.label), ord: num(r.ord),
      right: num(r.right), wrong: num(r.wrong), nocp: num(r.nocp),
    });
  }
  for (const r of totals) {
    if (!isTool(r.tool)) continue;
    pd(r).totals[r.tool] = { tool: r.tool, right: num(r.right), wrong: num(r.wrong), nocp: num(r.nocp), pairedRight: num(r.paired_right) };
  }
  for (const r of coverage) {
    if (!isTool(r.tool)) continue;
    const g = str(r.grp) as OriginGroup;
    if (!ORIGIN_GROUPS.includes(g)) continue;
    pd(r).coverage.push({ tool: r.tool, group: g, functions: num(r.functions), pairedRight: num(r.paired_right) });
  }
  for (const d of list) {
    for (const t of TOOL_IDS) {
      if (!d.tools[t] || !d.totals[t]) throw new Error(`${d.pair}: ${t} missing from the snapshot`);
    }
  }
  const g = godotRun[0];
  if (!g) throw new Error("no Godot run record in the snapshot");
  const seededRes = await fetch(`${import.meta.env.BASE_URL}seeded.json`);
  if (!seededRes.ok) throw new Error(`seeded.json: HTTP ${seededRes.status}`);
  const seeded = (await seededRes.json()) as Seeded;
  return {
    pairs: list,
    byPair,
    seeded,
    godot: {
      rows: godot.map((r) => ({
        key: str(r.key), label: str(r.label), cons: r.cons == null ? null : str(r.cons), graded: str(r.status) === "graded",
        right: num(r.right), wrong: num(r.wrong), nocp: num(r.nocp),
        functions: num(r.functions), pairedRight: num(r.paired_right),
        ownFunctions: num(r.own_functions), ownRight: num(r.own_right),
        cgFunctions: num(r.cg_functions), cgRight: num(r.cg_right),
        note: r.note == null ? null : str(r.note),
      })),
      run: {
        bindiffS: num(g.bindiff_s), bindiffShippedS: num(g.bindiff_shipped_s), vtStoppedS: num(g.vt_stopped_s),
        analysisOldS: num(g.analysis_old_s), analysisNewS: num(g.analysis_new_s),
        matcherRustS: num(g.matcher_rust_s), matcherPyLoS: num(g.matcher_py_lo_s), matcherPyHiS: num(g.matcher_py_hi_s),
        extractOldS: num(g.extract_old_s), extractNewS: num(g.extract_new_s),
        topWrongStep: str(g.top_wrong_step), topWrong: num(g.top_wrong), breakdownWrong: num(g.breakdown_wrong),
      },
    },
  };
}
