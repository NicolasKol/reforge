import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import type { Bundle, DatasetIndex } from '../src/core/bundle.ts';

export const APP_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
export const DATA_DIR = path.join(APP_ROOT, 'public', 'data');

const HOW_TO_EXPORT =
  'Run `npm run export` first: the tests check the gate module against the exported bundles of every configured dataset.';

/** The exported dataset index. Throws (does not skip) when nothing was exported. */
export function loadIndex(): DatasetIndex {
  const file = path.join(DATA_DIR, 'index.json');
  if (!existsSync(file)) throw new Error(`${file} does not exist. ${HOW_TO_EXPORT}`);
  return JSON.parse(readFileSync(file, 'utf8')) as DatasetIndex;
}

const cache = new Map<string, Bundle>();

export function loadBundle(id: string): Bundle {
  const cached = cache.get(id);
  if (cached) return cached;
  const entry = loadIndex().datasets.find((d) => d.id === id);
  if (!entry) throw new Error(`Dataset "${id}" is not in public/data/index.json. ${HOW_TO_EXPORT}`);
  const bundle = JSON.parse(readFileSync(path.join(DATA_DIR, entry.file), 'utf8')) as Bundle;
  cache.set(id, bundle);
  return bundle;
}

/** Ids of every dataset in datasets.config.json: all of them are required by the tests. */
export function configuredDatasetIds(): string[] {
  const config = JSON.parse(readFileSync(path.join(APP_ROOT, 'datasets.config.json'), 'utf8')) as { datasets: { id: string }[] };
  return config.datasets.map((d) => d.id);
}

/** Throws, naming what is missing, when the index lacks a required dataset. No skipping. */
export function assertExported(index: DatasetIndex, ids: readonly string[]): void {
  const have = new Set(index.datasets.map((d) => d.id));
  const missing = ids.filter((id) => !have.has(id));
  if (missing.length > 0) {
    throw new Error(`Dataset(s) ${missing.join(', ')} listed in datasets.config.json but not in public/data/index.json. ${HOW_TO_EXPORT}`);
  }
}
