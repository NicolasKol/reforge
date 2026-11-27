/** Every dataset in datasets.config.json is required: a missing bundle fails the suite. */
import { describe, expect, it } from 'vitest';
import type { DatasetIndex } from '../src/core/bundle.ts';
import { assertExported, configuredDatasetIds, loadIndex } from './helpers.ts';

describe('required datasets', () => {
  it('names the missing dataset and tells the reader to run npm run export', () => {
    const index: DatasetIndex = { schema_version: 1, datasets: [{ id: 'published', label: 'P', kind: 'published-artifacts', file: 'published.json', generated_at: 'x', functions: 1 }] };
    expect(() => assertExported(index, ['published', 'fix-replay'])).toThrow(/fix-replay.*npm run export/s);
    expect(() => assertExported(index, ['published'])).not.toThrow();
  });

  it('finds every dataset of datasets.config.json in the exported index', () => {
    const ids = configuredDatasetIds();
    expect(ids.length).toBeGreaterThanOrEqual(2);
    expect(() => assertExported(loadIndex(), ids)).not.toThrow();
  });
});
