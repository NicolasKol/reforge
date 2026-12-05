// The small tables of the Tools story, read and summed as SQL in DuckDB. This is the normal build.
// rows.plain.ts gives the same rows without DuckDB, for a build that cannot ship the engine.
import { loadTable, query } from "./db";
import type { ToolRows } from "./rows";

export async function loadRows(): Promise<ToolRows> {
  await Promise.all([
    loadTable("pairs.json", "pairs", "rows"),
    loadTable("tools.json", "tools", "rows"),
    loadTable("grades.json", "grades", "rows"),
    loadTable("coverage.json", "coverage", "rows"),
    loadTable("story.json", "story", "rows"),
    loadTable("godot.json", "godot", "rows"),
    loadTable("godot_run.json", "godot_run", "rows"),
  ]);

  const [pairs, tools, steps, totals, coverage, story, godot, godotRun] = await Promise.all([
    query(`SELECT pair, name, older, newer, settings, CAST(functions AS INTEGER) AS functions FROM pairs`),
    query(`SELECT pair, tool, config, consultation FROM tools`),
    query(`SELECT pair, tool, "key", label, CAST(ord AS INTEGER) AS ord,
                  CAST("right" AS INTEGER) AS "right", CAST(wrong AS INTEGER) AS wrong, CAST(nocp AS INTEGER) AS nocp
           FROM grades WHERE level = 'step' ORDER BY pair, tool, ord`),
    query(`SELECT pair, tool, CAST("right" AS INTEGER) AS "right", CAST(wrong AS INTEGER) AS wrong,
                  CAST(nocp AS INTEGER) AS nocp, CAST(paired_right AS INTEGER) AS paired_right
           FROM grades WHERE level = 'total'`),
    // coverage by origin, with libraries folded together and a row for all functions
    query(`SELECT pair, tool, COALESCE("group", 'all') AS grp,
                  CAST(SUM(functions) AS INTEGER) AS functions,
                  CAST(SUM(paired_right) AS INTEGER) AS paired_right
           FROM coverage GROUP BY GROUPING SETS ((pair, tool, "group"), (pair, tool))`),
    query(`SELECT * FROM story`),
    query(`SELECT * FROM godot`),
    query(`SELECT * FROM godot_run`),
  ]);
  return { pairs, tools, steps, totals, coverage, story, godot, godotRun };
}
