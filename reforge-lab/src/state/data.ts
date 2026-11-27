/** Loading of the dataset index and bundles from the app's own origin, and hash routing. */

import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import { BUNDLE_SCHEMA_VERSION } from '../core/bundle.ts';
import type { Bundle, DatasetIndex, DatasetIndexEntry } from '../core/bundle.ts';
import { validateScoresFile, validateScoresIndex } from '../core/scores.ts';
import type { ScoresFile } from '../core/scores.ts';
import { formatRoute, parseRoute } from './route.ts';
import type { Route } from './route.ts';
import { resolveScoresState, scoresEntry } from './scoresState.ts';
import type { Fetched, ScoresState } from './scoresState.ts';

export type Loadable<T> =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; value: T };

const DATA_BASE = `${import.meta.env.BASE_URL}data/`;

async function fetchJson(file: string, signal: AbortSignal): Promise<unknown> {
  const url = `${DATA_BASE}${file}`;
  // no-store: after a re-export the index and the bundle must come from the same run.
  const res = await fetch(url, { signal, cache: 'no-store' });
  if (!res.ok) throw new Error(`${url} could not be loaded (HTTP ${res.status}). Run "npm run export" to create it.`);
  const text = await res.text();
  try {
    return JSON.parse(text) as unknown;
  } catch {
    // The dev server answers a missing file with the app's own HTML.
    throw new Error(`${url} is missing or is not JSON. Run "npm run export" to create it.`);
  }
}

function useLoad<T>(key: string | null, load: (signal: AbortSignal) => Promise<T>): Loadable<T> {
  const [state, setState] = useState<{ key: string | null; value: Loadable<T> }>({
    key,
    value: { status: 'loading' },
  });

  useEffect(() => {
    if (key === null) return;
    const controller = new AbortController();
    load(controller.signal).then(
      (value) => setState({ key, value: { status: 'ready', value } }),
      (err: unknown) => {
        if (controller.signal.aborted) return;
        setState({ key, value: { status: 'error', message: err instanceof Error ? err.message : String(err) } });
      },
    );
    return () => controller.abort();
    // `load` is recreated on every render and deliberately left out: `key` identifies what is loaded.
  }, [key]);

  // A result for a previous key is stale: report loading until the new one arrives.
  return state.key === key ? state.value : { status: 'loading' };
}

export function useDatasetIndex(): Loadable<DatasetIndex> {
  return useLoad('index', async (signal) => {
    const index = (await fetchJson('index.json', signal)) as DatasetIndex;
    if (index.schema_version !== BUNDLE_SCHEMA_VERSION) {
      throw new Error(
        `data/index.json has schema version ${String(index.schema_version)}; this app reads version ${BUNDLE_SCHEMA_VERSION}. Run "npm run export" again.`,
      );
    }
    if (!Array.isArray(index.datasets) || index.datasets.length === 0) {
      throw new Error('data/index.json lists no datasets. Run "npm run export".');
    }
    return index;
  });
}

const bundleCache = new Map<string, Bundle>();

export function useBundle(entry: DatasetIndexEntry | null): Loadable<Bundle> {
  const cacheKey = entry ? `${entry.id}@${entry.generated_at}` : null;
  const loaded = useLoad(cacheKey, async (signal) => {
    const cached = bundleCache.get(cacheKey!);
    if (cached) return cached;
    const bundle = (await fetchJson(entry!.file, signal)) as Bundle;
    if (bundle.schema_version !== BUNDLE_SCHEMA_VERSION) {
      throw new Error(
        `data/${entry!.file} has schema version ${String(bundle.schema_version)}; this app reads version ${BUNDLE_SCHEMA_VERSION}. Run "npm run export" again.`,
      );
    }
    if (bundle.dataset.id !== entry!.id) {
      throw new Error(`data/${entry!.file} contains dataset "${bundle.dataset.id}", but the index lists it as "${entry!.id}".`);
    }
    bundleCache.set(cacheKey!, bundle);
    return bundle;
  });
  // A dataset already loaded in this page is shown at once when switched back to.
  const cached = cacheKey === null ? undefined : bundleCache.get(cacheKey);
  return cached ? { status: 'ready', value: cached } : loaded;
}

// ── Scores ──────────────────────────────────────────────────────────────────

/**
 * Fetch a file that may legitimately not exist. A missing file is HTTP 404
 * on a static server and the app's own HTML on the dev server; both are
 * `absent`. What exists is parsed and checked; a failed check is `invalid`
 * with the checker's message.
 */
async function fetchChecked<T>(file: string, signal: AbortSignal, check: (raw: unknown, where: string) => T): Promise<Fetched<T>> {
  const url = `${DATA_BASE}${file}`;
  // no-store: after a rescore the index and the scores file must come from the same run.
  const res = await fetch(url, { signal, cache: 'no-store' });
  if (res.status === 404) return { status: 'absent' };
  if (!res.ok) return { status: 'invalid', message: `${url} could not be loaded (HTTP ${res.status}).` };
  const text = await res.text();
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    // HTML where JSON should be is the dev server's answer to a missing file; anything else is a broken file.
    if (/^\s*</.test(text)) return { status: 'absent' };
    return { status: 'invalid', message: `${url} is not JSON. Run "npm run rescore" again.` };
  }
  try {
    return { status: 'ready', value: check(raw, `data/${file}`) };
  } catch (err) {
    return { status: 'invalid', message: err instanceof Error ? err.message : String(err) };
  }
}

function asFetched<T>(loaded: Loadable<Fetched<T>>): Fetched<T> {
  if (loaded.status === 'ready') return loaded.value;
  if (loaded.status === 'error') return { status: 'invalid', message: loaded.message };
  return { status: 'loading' };
}

const scoresCache = new Map<string, Fetched<ScoresFile>>();

/**
 * The scores of one loaded dataset. The index is small and always read (the
 * navigation needs it); the scores file is read only when `wanted`, checked
 * with the schema's validator, and kept for the page's lifetime like a bundle.
 */
export function useScores(
  dataset: { id: string; label: string; bundleGeneratedAt: string } | null,
  wanted: boolean,
): { state: ScoresState; /** Whether the scores index lists the dataset; null while that is not known. */ listed: boolean | null } {
  const index = asFetched(useLoad('scores-index', (signal) => fetchChecked('scores-index.json', signal, validateScoresIndex)));
  const entry = dataset === null ? null : scoresEntry(index, dataset.id);
  const usable = entry !== null && dataset !== null && entry.bundle_generated_at === dataset.bundleGeneratedAt;
  const cacheKey = usable && wanted ? `${entry.id}@${entry.generated_at}` : null;
  const loaded = useLoad(cacheKey, async (signal) => {
    const cached = scoresCache.get(cacheKey!);
    if (cached) return cached;
    const file = await fetchChecked(entry!.file, signal, validateScoresFile);
    // An invalid or absent file is not kept: the next visit asks again.
    if (file.status === 'ready') scoresCache.set(cacheKey!, file);
    return file;
  });
  const file = cacheKey === null ? null : (scoresCache.get(cacheKey) ?? asFetched(loaded));
  return {
    state: dataset === null ? { status: 'loading' } : resolveScoresState(index, dataset, file),
    listed: dataset === null || index.status === 'loading' ? null : entry !== null,
  };
}

function subscribeHash(callback: () => void): () => void {
  window.addEventListener('hashchange', callback);
  return () => window.removeEventListener('hashchange', callback);
}

export function useRoute(): Route {
  const hash = useSyncExternalStore(subscribeHash, () => window.location.hash);
  return useMemo(() => parseRoute(hash), [hash]);
}

export function navigate(route: Route): void {
  const next = formatRoute(route);
  if (window.location.hash !== next) window.location.hash = next;
}

export function hrefFor(route: Route): string {
  return formatRoute(route);
}
