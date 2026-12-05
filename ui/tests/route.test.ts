import { describe, expect, it } from 'vitest';
import type { JoinedRow } from '../src/core/bundle.ts';
import { functionIdentities, yieldByLevel } from '../src/core/stats.ts';
import { DEFAULT_ROUTE, formatRoute, parseRoute } from '../src/state/route.ts';
import { loadBundle } from './helpers.ts';

describe('hash routing', () => {
  it('falls back to the corpus view', () => {
    expect(parseRoute('')).toEqual(DEFAULT_ROUTE);
    expect(parseRoute('#/nonsense?ds=x')).toEqual({ ...DEFAULT_ROUTE, dataset: 'x' });
  });

  it('round-trips a function id with separators and slashes', () => {
    const route = {
      view: 'function' as const,
      dataset: 'fix-replay',
      program: 't11_mixed_stress',
      fn: 't11_mixed_stress|/tmp/reforge_builds/t11_mixed_stress/src/reporting.c|3|6|print_divider',
    };
    expect(parseRoute(formatRoute(route))).toEqual(route);
  });

  it('keeps a question mark inside a value', () => {
    expect(parseRoute('#/function?f=a?b').fn).toBe('a?b');
  });

  it('omits unset parts', () => {
    expect(formatRoute({ ...DEFAULT_ROUTE, view: 'gates' })).toBe('#/gates');
  });
});

describe('functionIdentities — published dataset', () => {
  const bundle = loadBundle('published');
  const rows = bundle.functions;

  it('covers every row of the program exactly once', () => {
    for (const program of bundle.programs) {
      const ids = functionIdentities(rows, program.test_case);
      const seen = ids.flatMap((f) => Object.values(f.rows).flat());
      const expected = rows.flatMap((r, i) => (r.test_case === program.test_case ? [i] : []));
      expect([...seen].sort((a, b) => a - b)).toEqual(expected);
    }
  });

  it('keeps the per-unit copies of a header function together and nameless rows apart', () => {
    const ids = functionIdentities(rows, 't01_crossfile_calls');
    const clamp = ids.find((f) => f.name === 'clamp_int')!;
    expect(clamp.rows.O0).toHaveLength(2);
    expect(clamp.hasCode && clamp.everEligible).toBe(true);
    const nameless = ids.filter((f) => f.name === null);
    expect(nameless.length).toBeGreaterThan(0);
    for (const f of nameless) {
      expect(f.id.startsWith('row:')).toBe(true);
      expect(Object.values(f.rows).flat()).toHaveLength(1);
    }
    // Declarations without code (printf and the like) are identities too, flagged as such.
    expect(ids.some((f) => !f.hasCode)).toBe(true);
  });
});

describe('per-level tables', () => {
  it('refuse a row at an unknown level instead of leaving it out', () => {
    const row = { ...loadBundle('published').functions[0]!, opt: 'Os' } as JoinedRow;
    expect(() => yieldByLevel([row], ['GOLD'])).toThrow(/unknown optimization level Os/);
  });
});
