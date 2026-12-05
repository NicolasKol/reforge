// DuckDB-WASM in a worker, fed with the JSON snapshot in ./data (via Arrow tables).
// Only the exception-handling bundle is shipped; every current browser supports it.
import * as duckdb from "@duckdb/duckdb-wasm";
import { Float64, Int32, Table, Utf8, vectorFromArray, type DataType, type Vector } from "apache-arrow";
import wasmUrl from "@duckdb/duckdb-wasm/dist/duckdb-eh.wasm?url";
import workerUrl from "@duckdb/duckdb-wasm/dist/duckdb-browser-eh.worker.js?url";

import type { Row } from "./rows";

interface Engine {
  conn: duckdb.AsyncDuckDBConnection;
}

let engine: Promise<Engine> | null = null;
const tables = new Map<string, Promise<void>>();

const dataUrl = (name: string) => `${import.meta.env.BASE_URL}${name}`;

function start(): Promise<Engine> {
  if (!engine) {
    engine = (async () => {
      const worker = new Worker(workerUrl);
      const db = new duckdb.AsyncDuckDB(new duckdb.VoidLogger(), worker);
      await db.instantiate(wasmUrl);
      return { conn: await db.connect() };
    })();
  }
  return engine;
}

/** Pick an Arrow type for one column of plain JSON values (nulls allowed). */
function columnType(values: unknown[]): DataType {
  let numeric = true;
  let integer = true;
  for (const v of values) {
    if (v == null) continue;
    if (typeof v === "number") {
      if (!Number.isInteger(v) || Math.abs(v) > 2147483647) integer = false;
    } else {
      numeric = false;
      break;
    }
  }
  if (!numeric) return new Utf8();
  return integer ? new Int32() : new Float64();
}

function toTable(columns: Record<string, unknown[]>): Table {
  const vectors: Record<string, Vector> = {};
  for (const [name, values] of Object.entries(columns)) {
    const type = columnType(values);
    const clean = type instanceof Utf8 ? values.map((v) => (v == null ? null : String(v))) : values;
    vectors[name] = vectorFromArray(clean as never[], type);
  }
  return new Table(vectors);
}

function rowsToColumns(rows: Record<string, unknown>[]): Record<string, unknown[]> {
  const names = new Set<string>();
  for (const r of rows) for (const k of Object.keys(r)) names.add(k);
  const cols: Record<string, unknown[]> = {};
  for (const n of names) cols[n] = rows.map((r) => r[n] ?? null);
  return cols;
}

/**
 * Load one JSON file of the snapshot into a table, once; concurrent callers share the load.
 * The JSON is turned into an Arrow table here and handed to DuckDB, which needs no extension.
 */
export function loadTable(file: string, table: string, shape: "rows" | "columns"): Promise<void> {
  if (!/^[a-z_0-9]+$/.test(table)) return Promise.reject(new Error(`bad table name ${table}`));
  let p = tables.get(table);
  if (!p) {
    p = (async () => {
      const { conn } = await start();
      const res = await fetch(dataUrl(file));
      if (!res.ok) throw new Error(`${file}: HTTP ${res.status}`);
      const json: unknown = await res.json();
      const cols = shape === "rows"
        ? rowsToColumns(json as Record<string, unknown>[])
        : (json as Record<string, unknown[]>);
      await conn.insertArrowTable(toTable(cols), { name: table, create: true });
    })();
    tables.set(table, p);
    p.catch(() => tables.delete(table)); // a failed load may be retried later
  }
  return p;
}

/** Run a parameterised query and return plain objects (BigInt turned into Number). */
export async function query(sql: string, params: unknown[] = []): Promise<Row[]> {
  const { conn } = await start();
  const stmt = await conn.prepare(sql);
  try {
    const result = await stmt.query(...params);
    return result.toArray().map((r) => {
      const o: Row = {};
      for (const [k, v] of Object.entries(r.toJSON() as Row)) o[k] = typeof v === "bigint" ? Number(v) : v;
      return o;
    });
  } finally {
    await stmt.close();
  }
}
