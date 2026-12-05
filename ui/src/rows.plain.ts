// The same rows as rows.duckdb.ts, from the same files, without DuckDB.
// Used by the artifact build: the engine's file is larger than one file of an artifact may be.
// The two must give the same page; the README says how that was compared.
import type { Row, ToolRows } from "./rows";

async function file(name: string): Promise<Row[]> {
  const res = await fetch(`${import.meta.env.BASE_URL}${name}`);
  if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
  return (await res.json()) as Row[];
}

const text = (v: unknown) => (v == null ? "" : String(v));
const count = (v: unknown) => (v == null ? 0 : Number(v));

export async function loadRows(): Promise<ToolRows> {
  const [pairs, tools, grades, cov, story, godot, godotRun] = await Promise.all([
    file("pairs.json"), file("tools.json"), file("grades.json"), file("coverage.json"),
    file("story.json"), file("godot.json"), file("godot_run.json"),
  ]);

  const steps = grades
    .filter((r) => r.level === "step")
    .sort((a, b) => text(a.pair).localeCompare(text(b.pair)) || text(a.tool).localeCompare(text(b.tool)) || count(a.ord) - count(b.ord));
  const totals = grades.filter((r) => r.level === "total");

  // coverage by origin, with libraries folded together and a row for all functions
  const sums = new Map<string, Row>();
  const add = (pair: string, tool: string, grp: string, r: Row) => {
    const key = `${pair}\u0000${tool}\u0000${grp}`;
    let s = sums.get(key);
    if (!s) sums.set(key, (s = { pair, tool, grp, functions: 0, paired_right: 0 }));
    s.functions = count(s.functions) + count(r.functions);
    s.paired_right = count(s.paired_right) + count(r.paired_right);
  };
  for (const r of cov) {
    add(text(r.pair), text(r.tool), r.group == null ? "all" : text(r.group), r);
    add(text(r.pair), text(r.tool), "all", r);
  }

  return { pairs, tools, steps, totals, coverage: [...sums.values()], story, godot, godotRun };
}
