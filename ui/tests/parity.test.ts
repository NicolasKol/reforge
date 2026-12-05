/**
 * Acceptance bar: with the pipeline's own parameters the TypeScript gate
 * module reproduces what the pipeline stored, for every row of every
 * exported dataset. A mismatch is a finding; nothing here is special-cased.
 */
import { describe, expect, it } from 'vitest';
import { asTier } from '../src/core/bundle.ts';
import { evaluateRow, publishedParams, recomputeAlignVerdict } from '../src/core/gates.ts';
import { checkParity, evaluateBundle } from '../src/core/stats.ts';
import { assertExported, configuredDatasetIds, loadBundle, loadIndex } from './helpers.ts';

const EXPECTED: Record<string, { rows: number; tiers: Record<string, number> }> = {
  published: { rows: 1792, tiers: { GOLD: 495, SILVER: 118, BRONZE: 80, '': 1099 } },
  'fix-replay': { rows: 1792, tiers: { GOLD: 560, SILVER: 127, BRONZE: 15, '': 1090 } },
};

describe('exported datasets', () => {
  it('include every dataset of datasets.config.json (run npm run export otherwise)', () => {
    assertExported(loadIndex(), configuredDatasetIds());
  });

  it('have expected values for every configured dataset', () => {
    expect(Object.keys(EXPECTED).sort()).toEqual(configuredDatasetIds().sort());
  });
});

for (const id of Object.keys(EXPECTED)) {
  describe(`parity with stored values — ${id}`, () => {
    const expected = EXPECTED[id]!;

    it(`has ${expected.rows} rows with the stored tier counts`, () => {
      const bundle = loadBundle(id);
      expect(bundle.functions).toHaveLength(expected.rows);
      const counts: Record<string, number> = { GOLD: 0, SILVER: 0, BRONZE: 0, '': 0 };
      for (const row of bundle.functions) counts[asTier(row.confidence_tier)]! += 1;
      expect(counts).toEqual(expected.tiers);
    });

    it('reproduces confidence_tier, is_high_confidence, hc_reject_reason and match kind on every row', () => {
      const bundle = loadBundle(id);
      const report = checkParity(bundle);
      expect(report.rows).toBe(expected.rows);
      // Print the rows themselves if this ever fails: each is a finding.
      expect(report.mismatches.slice(0, 20)).toEqual([]);
      expect(report.mismatches).toHaveLength(0);
    });

    it('recomputes the stage-3 alignment verdict from the stored candidates for every aligned row', () => {
      const bundle = loadBundle(id);
      const params = publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });
      let aligned = 0;
      const wrong: unknown[] = [];
      for (const row of bundle.functions) {
        const entry = bundle.alignment[row.key];
        expect(entry, `alignment entry for ${row.key}`).toBeDefined();
        if (entry!.kind !== 'pair') {
          // Functions stage 3 never aligned keep the verdict stage 5 gave them.
          expect(row.align_verdict).toBe('NON_TARGET');
          continue;
        }
        aligned += 1;
        const detail = recomputeAlignVerdict(entry!.candidates, params);
        if (detail.verdict !== row.align_verdict || detail.verdict !== entry!.verdict) {
          wrong.push({ key: row.key, stored: row.align_verdict, computed: detail });
        }
      }
      expect(wrong).toEqual([]);
      expect(aligned).toBe(702);
    });

    it('gives the same result whether the verdict is stored or recomputed', () => {
      const bundle = loadBundle(id);
      const params = publishedParams({ tierRequiresName: bundle.policy.tier_requires_name });
      const viaCandidates = evaluateBundle(bundle, params);
      bundle.functions.forEach((row, i) => {
        expect(viaCandidates[i]).toEqual(evaluateRow(row, null, params));
      });
    });

    it('needs the dataset\'s own name rule to do so', () => {
      // Guards against the parity being insensitive to the policy flag where it matters.
      const bundle = loadBundle(id);
      const flipped = publishedParams({ tierRequiresName: !bundle.policy.tier_requires_name });
      const differing = bundle.functions.filter(
        (row) => evaluateRow(row, null, flipped).tier !== row.confidence_tier,
      ).length;
      const namelessJoined = bundle.functions.filter(
        (row) =>
          row.stable_key === null &&
          (row.ghidra_match_kind === 'JOINED_STRONG' || row.ghidra_match_kind === 'JOINED_WEAK'),
      ).length;
      expect(differing).toBe(namelessJoined);
    });
  });
}
