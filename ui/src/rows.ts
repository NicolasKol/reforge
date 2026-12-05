// The small tables behind the Tools story, as plain rows.
// The normal build reads them through DuckDB; the artifact build reads the same files directly.
export type Row = Record<string, unknown>;

export interface ToolRows {
  pairs: Row[];
  tools: Row[];
  /** grades of one step of one tool, in the tool's run order */
  steps: Row[];
  totals: Row[];
  /** functions and functions paired right by origin group (`grp`), with a row for all functions */
  coverage: Row[];
  story: Row[];
  godot: Row[];
  godotRun: Row[];
}

/** The build mode is fixed when the site is built, so only one of the two readers is shipped. */
export async function loadRows(): Promise<ToolRows> {
  if (import.meta.env.MODE === "artifact") return (await import("./rows.plain")).loadRows();
  return (await import("./rows.duckdb")).loadRows();
}
