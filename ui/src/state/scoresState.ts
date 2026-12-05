/**
 * What the app knows about the scores of the current dataset. Three outcomes
 * a reader must be able to tell apart — none exported, a file that does not
 * hold up, loaded — plus loading. No React here; data.ts feeds it.
 */

import type { ScoresFile, ScoresIndex, ScoresIndexEntry } from '../core/scores.ts';

export type ScoresState =
  | { status: 'loading' }
  /** Nothing was exported for this dataset: no scores index, or no entry in it. */
  | { status: 'none'; message: string }
  /** Something was exported and cannot be used; `message` says what the validator (or the loader) found. */
  | { status: 'invalid'; message: string }
  | { status: 'ready'; scores: ScoresFile; entry: ScoresIndexEntry };

/** One fetched and checked JSON document. `absent`: the file is not there at all. */
export type Fetched<T> =
  | { status: 'loading' }
  | { status: 'absent' }
  | { status: 'invalid'; message: string }
  | { status: 'ready'; value: T };

const HOW = 'Run "npm run rescore" after "npm run export".';

/** The index entry of a dataset, when the index is loaded and lists it. */
export function scoresEntry(index: Fetched<ScoresIndex>, datasetId: string): ScoresIndexEntry | null {
  return index.status === 'ready' ? (index.value.datasets.find((d) => d.id === datasetId) ?? null) : null;
}

/**
 * Combine the index, the dataset and its scores file into one state.
 * `file` is null while no file has been asked for (no entry to ask with).
 */
export function resolveScoresState(
  index: Fetched<ScoresIndex>,
  dataset: { id: string; label: string; bundleGeneratedAt: string },
  file: Fetched<ScoresFile> | null,
): ScoresState {
  if (index.status === 'loading') return { status: 'loading' };
  if (index.status === 'absent') {
    return { status: 'none', message: `No scores have been exported (data/scores-index.json does not exist). ${HOW}` };
  }
  if (index.status === 'invalid') return { status: 'invalid', message: index.message };

  const entry = scoresEntry(index, dataset.id);
  if (entry === null) {
    return { status: 'none', message: `No scores have been exported for "${dataset.label}": data/scores-index.json does not list it. ${HOW}` };
  }
  if (entry.bundle_generated_at !== dataset.bundleGeneratedAt) {
    return {
      status: 'invalid',
      message:
        `The scores were made from another export of this dataset (bundle of ${entry.bundle_generated_at}; ` +
        `the bundle loaded here is of ${dataset.bundleGeneratedAt}). ${HOW}`,
    };
  }
  if (file === null || file.status === 'loading') return { status: 'loading' };
  if (file.status === 'absent') {
    return { status: 'invalid', message: `data/${entry.file} is listed in data/scores-index.json but does not exist. ${HOW}` };
  }
  if (file.status === 'invalid') return { status: 'invalid', message: file.message };

  const scores = file.value;
  if (scores.dataset_id !== entry.id || scores.kind !== entry.kind || scores.provenance.generated_at !== entry.generated_at) {
    return {
      status: 'invalid',
      message: `data/${entry.file} is not the file data/scores-index.json describes (dataset, kind or generation time differ). ${HOW}`,
    };
  }
  return { status: 'ready', scores, entry };
}
