// Holds the copied gate engine to the stored pipeline values, row by row, for both datasets,
// and prints the yields the Lab page will show. Run: node scripts/check_lab_parity.ts
import { readFileSync } from 'node:fs';
import { evaluateRow, publishedParams } from '../src/lab/gates.ts';
import { classRow, evaluate, evaluateBuild, publishedSetting, READINGS, type BuildDataset, type LabDataset } from '../src/lab/model.ts';
import { GATE_IDS } from '../src/lab/gates.ts';

const load = (name: string): LabDataset => JSON.parse(readFileSync(new URL(`../data/${name}.json`, import.meta.url), 'utf8'));
const published = load('lab_published');
const corrected = load('lab_corrected');

let bad = 0;
for (const [name, ds] of [['published', published], ['corrected', corrected]] as const) {
  const params = publishedParams({ tierRequiresName: ds.tier_requires_name });
  for (const row of ds.rows) {
    const r = evaluateRow(row, null, params);
    const ok = r.isHighConfidence === row.is_high_confidence
      && (r.rejectReason ?? null) === (row.hc_reject_reason || null)
      && r.tier === (row.confidence_tier ?? '')
      && r.matchKind === row.ghidra_match_kind;
    if (!ok) {
      bad += 1;
      if (bad <= 5) console.log('MISMATCH', name, row.key, r.rejectReason, row.hc_reject_reason, r.tier, row.confidence_tier, r.matchKind, row.ghidra_match_kind);
    }
  }
  console.log(`${name}: ${ds.rows.length} rows checked`);
}
const pct = (y: { pass: number; eligible: number }) => `${((100 * y.pass) / y.eligible).toFixed(1)} % of ${y.eligible}`;
for (const data of ['published', 'byte', 'corrected'] as const) {
  const e = evaluate(published, corrected, { ...publishedSetting(), data });
  console.log(data.padEnd(10), e.yields.map(pct).join(' | '), '| under 10 bytes:', `${e.small.pass} of ${e.small.eligible}`, '| stopped by', JSON.stringify(e.stoppedBy));
}
// The two Windows builds come as counts per gate outcome. At the setting the chain ran with, the
// engine must give the stored GOLD count of every yield row and the stored first failing gate.
for (const id of ['openttd', 'godot'] as const) {
  const ds: BuildDataset = JSON.parse(readFileSync(new URL(`../data/lab_${id}.json`, import.meta.url), 'utf8'));
  for (const reading of READINGS) {
    const e = evaluateBuild(ds, { ...publishedSetting(id), data: reading });
    const st = ds.readings[reading].stored;
    const diffs = [
      ...e.yields.filter((y) => y.pass !== st.gold[y.level] || y.eligible !== st.base[y.level]).map((y) => `yield ${y.level}`),
      ...GATE_IDS.filter((g) => e.stoppedBy[g] !== st.stopped[g]).map((g) => `gate ${g}`),
    ];
    if (diffs.length) { bad += diffs.length; console.log('MISMATCH', id, reading, diffs.join(', ')); }
    console.log(id.padEnd(8), reading.padEnd(10), e.yields.map((y) => `${y.level} ${pct(y)}`).join(' | '), '| under 10 bytes:', `${e.small.pass} of ${e.small.eligible}`);
  }
}
// The Truth page quotes the first failing gate of ALL records (not only those with source lines) from the
// reports. The count tables must give the same numbers, gate by gate, and the same GOLD count.
{
  const real = JSON.parse(readFileSync(new URL('../data/truth.json', import.meta.url), 'utf8')).real;
  const params = publishedParams({ tierRequiresName: false });
  for (const id of ['openttd', 'godot'] as const) {
    const ds: BuildDataset = JSON.parse(readFileSync(new URL(`../data/lab_${id}.json`, import.meta.url), 'utf8'));
    const stops = GATE_IDS.map(() => 0);
    let gold = 0;
    let noLines = 0;
    for (const [, flags, bin, n] of ds.readings.main.classes) {
      const r = evaluateRow(classRow(flags, bin), null, params);
      if (r.rejectReason) stops[GATE_IDS.indexOf(r.rejectReason)]! += n;
      else gold += n;
      if (!(flags & 1)) noLines += n;
    }
    const want = real.first_fail[id];
    const same = stops.every((n, i) => n === want.stops[i]) && gold === want.gold && noLines === want.no_lines;
    if (!same) { bad += 1; console.log('MISMATCH', id, 'first failing gate, all records', stops.join(' '), gold, noLines, 'quoted', want.stops.join(' '), want.gold, want.no_lines); }
    console.log(id.padEnd(8), 'all records ', stops.join(' / '), '| GOLD', gold, '| no source line', noLines);
  }
}
if (bad) { console.error(`${bad} rows differ from the stored values`); process.exit(1); }
console.log('parity holds');
