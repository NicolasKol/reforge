/**
 * Exported files are shared, so their provenance must not name a location on the
 * machine that built them: every recorded path is relative to the lab folder.
 */
import { readFileSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { recordedPath } from '../tools/exporter.ts';
import { DATA_DIR } from './helpers.ts';

/** A Windows drive path, a UNC path, or a Unix home directory. */
const ABSOLUTE_LOCAL = /^(?:[A-Za-z]:[\\/]|\\\\|\/(?:Users|home)\/)/;

function strings(value: unknown, where: string, out: [string, string][]): [string, string][] {
  if (typeof value === 'string') out.push([where, value]);
  else if (Array.isArray(value)) value.forEach((v, i) => strings(v, `${where}[${i}]`, out));
  else if (value !== null && typeof value === 'object') {
    for (const [k, v] of Object.entries(value)) strings(v, `${where}.${k}`, out);
  }
  return out;
}

describe('recorded paths', () => {
  it('are relative to the given folder, with forward slashes', () => {
    const base = path.resolve('some', 'lab');
    expect(recordedPath(path.resolve('some', 'pipeline', 'artifacts'), base)).toBe('../pipeline/artifacts');
    expect(recordedPath(path.join(base, 'data', 'overlay.json'), base)).toBe('data/overlay.json');
    expect(recordedPath(base, base)).toBe('.');
  });

  it('stay as given when no folder is named', () => {
    const absolute = path.resolve('some', 'pipeline');
    expect(recordedPath(absolute, undefined)).toBe(absolute);
  });

  it('name no local location in the provenance of any exported file', () => {
    const files = readdirSync(DATA_DIR).filter((f) => f.endsWith('.json'));
    expect(files.length).toBeGreaterThan(0);
    const found: string[] = [];
    for (const file of files) {
      const doc = JSON.parse(readFileSync(path.join(DATA_DIR, file), 'utf8')) as { provenance?: unknown };
      for (const [where, value] of strings(doc.provenance ?? null, 'provenance', [])) {
        if (ABSOLUTE_LOCAL.test(value)) found.push(`${file} ${where}: ${value}`);
      }
    }
    expect(found).toEqual([]);
  });
});
