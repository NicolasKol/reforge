import { useMemo, useState } from 'react';
import { AmbiguityChart } from '../components/AmbiguityChart.tsx';
import { EcdfChart } from '../components/EcdfChart.tsx';
import { TierBar } from '../components/Tier.tsx';
import { TierTransitions } from '../components/TierTransitions.tsx';
import { YieldChart } from '../components/YieldChart.tsx';
import { LEVELS } from '../core/bundle.ts';
import type { Bundle } from '../core/bundle.ts';
import { candidateAmbiguity, tierMetricEcdfs, tierTrajectories } from '../core/charts.ts';
import type { EcdfByLevel } from '../core/charts.ts';
import { formatPercent, programSummaries, storedTiers, yieldByLevel } from '../core/stats.ts';
import type { LevelYield } from '../core/stats.ts';
import type { Denominator } from '../state/gateView.ts';
import { hrefFor } from '../state/data.ts';
import type { Route } from '../state/route.ts';

function fraction(y: LevelYield, denominator: Denominator): { gold: number; of: number; share: number | null } {
  return denominator === 'eligible'
    ? { gold: y.gold, of: y.eligible, share: y.yieldEligible }
    : { gold: y.goldInInventory, of: y.inventory, share: y.yieldInventory };
}

function YieldCell({ y, denominator }: { y: LevelYield; denominator: Denominator }) {
  const f = fraction(y, denominator);
  return (
    <td className="num yieldcell">
      <span className="frac">
        {f.gold}/{f.of}
      </span>
      <span className="pct">{formatPercent(f.share)}</span>
      <span className="meter" aria-hidden="true">
        <span style={{ width: `${(f.share ?? 0) * 100}%` }} />
      </span>
    </td>
  );
}

/** Upper end of an x axis that holds every value: the largest value, rounded up to a whole number (at least 1). */
function axisEnd(ecdfs: EcdfByLevel): number {
  return Math.max(1, Math.ceil(Math.max(...LEVELS.map((level) => ecdfs[level].xs.at(-1) ?? 0))));
}

/** The corpus as stored: programs × levels, tiers, yield under both denominators. */
export function Corpus({ bundle, route }: { bundle: Bundle; route: Route }) {
  const rows = bundle.functions;
  const tiers = useMemo(() => storedTiers(rows), [rows]);
  const levels = useMemo(() => yieldByLevel(rows, tiers), [rows, tiers]);
  const programs = useMemo(() => programSummaries(rows, tiers), [rows, tiers]);
  const trajectories = useMemo(() => tierTrajectories(rows, tiers), [rows, tiers]);
  const ambiguity = useMemo(() => candidateAmbiguity(bundle), [bundle]);
  const placeholder = useMemo(() => tierMetricEcdfs(rows, tiers, 'GOLD', 'placeholder_type_rate'), [rows, tiers]);
  const insnRatio = useMemo(() => tierMetricEcdfs(rows, tiers, 'GOLD', 'insn_to_c_ratio'), [rows, tiers]);
  const insnEnd = axisEnd(insnRatio);
  const [denominator, setDenominator] = useState<Denominator>('eligible');

  const c = bundle.provenance.counts;
  const programByName = new Map(bundle.programs.map((p) => [p.test_case, p]));
  const inventory = levels[0]?.inventory ?? 0;

  return (
    <div className="view">
      <div className="grid-chart">
        <section className="panel">
          <div className="panel-head">
            <h2>Levels</h2>
            <span className="sub">stored tiers</span>
          </div>
          <div className="scroll-x">
          <table className="data">
            <thead>
              <tr>
                <th rowSpan={2}>Level</th>
                <th rowSpan={2} className="num">DWARF rows</th>
                <th colSpan={5}>Tier</th>
                <th colSpan={3} className="group">Eligible at this level</th>
                <th colSpan={3} className="group">Fixed -O0 inventory</th>
              </tr>
              <tr>
                <th>breakdown</th>
                <th className="num">GOLD</th>
                <th className="num">SILVER</th>
                <th className="num">BRONZE</th>
                <th className="num">none</th>
                <th className="num group">eligible</th>
                <th className="num">GOLD</th>
                <th className="num">yield</th>
                <th className="num group">present</th>
                <th className="num">GOLD</th>
                <th className="num">yield</th>
              </tr>
            </thead>
            <tbody>
              {levels.map((y) => (
                <tr key={y.level}>
                  <th scope="row">-{y.level}</th>
                  <td className="num">{y.functions}</td>
                  <td className="barcell"><TierBar counts={y.tiers} /></td>
                  <td className="num">{y.tiers.GOLD}</td>
                  <td className="num">{y.tiers.SILVER}</td>
                  <td className="num">{y.tiers.BRONZE}</td>
                  <td className="num muted">{y.tiers.none}</td>
                  <td className="num group">{y.eligible}</td>
                  <td className="num">{y.gold}</td>
                  <td className="num strong">{formatPercent(y.yieldEligible)}</td>
                  <td className="num group">{y.present}/{y.inventory}</td>
                  <td className="num">{y.goldInInventory}</td>
                  <td className="num strong">{formatPercent(y.yieldInventory)}</td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
          <p className="note">
            Yield is GOLD over a denominator. <b>Eligible at this level</b>: rows the pipeline could still see in that
            binary (address range, oracle ACCEPT, not a compiler helper). <b>Fixed -O0 inventory</b>: the {inventory}{' '}
            distinct functions eligible at -O0, counted once each; a function that loses its address range at a higher
            level stays in this denominator.
          </p>
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>Yield by level</h2>
          </div>
          <YieldChart
            caption="GOLD yield per optimization level under both denominators"
            series={[
              { id: 'eligible', label: 'eligible at this level', className: 'series-current', values: levels.map((y) => y.yieldEligible), annotate: 'above' },
              { id: 'inventory', label: `fixed -O0 inventory (${inventory})`, className: 'series-inventory', values: levels.map((y) => y.yieldInventory), annotate: 'below' },
            ]}
          />
        </section>
      </div>

      <section className="panel">
        <div className="panel-head">
          <h2>Programs</h2>
          <div className="seg" role="group" aria-label="Yield denominator">
            <button type="button" className={denominator === 'eligible' ? 'on' : ''} aria-pressed={denominator === 'eligible'} onClick={() => setDenominator('eligible')}>
              eligible at this level
            </button>
            <button type="button" className={denominator === 'inventory' ? 'on' : ''} aria-pressed={denominator === 'inventory'} onClick={() => setDenominator('inventory')}>
              fixed -O0 inventory
            </button>
          </div>
        </div>
        <div className="scroll-x">
        <table className="data programs">
          <thead>
            <tr>
              <th rowSpan={2}>Program</th>
              <th rowSpan={2} className="num">source files</th>
              <th rowSpan={2} className="num">source functions</th>
              {levels.map((y) => (
                <th key={y.level} colSpan={2} className="group">-{y.level}</th>
              ))}
            </tr>
            <tr>
              {levels.map((y) => [
                <th key={`${y.level}t`} className="group">tiers</th>,
                <th key={`${y.level}y`} className="num">GOLD / denominator</th>,
              ])}
            </tr>
          </thead>
          <tbody>
            {programs.map((p) => (
              <tr key={p.testCase}>
                <th scope="row" className="name">
                  <a href={hrefFor({ ...route, view: 'function', program: p.testCase, fn: null })}>{p.testCase}</a>
                </th>
                <td className="num">{programByName.get(p.testCase)?.source_files.length ?? '–'}</td>
                <td className="num">{programByName.get(p.testCase)?.ts_functions.length ?? '–'}</td>
                {p.levels.map((y) => [
                  <td key={`${y.level}t`} className="barcell group">
                    <TierBar counts={{ ...y.tiers, none: 0 }} total={Math.max(y.eligible, y.tiers.GOLD + y.tiers.SILVER + y.tiers.BRONZE)} />
                  </td>,
                  <YieldCell key={`${y.level}y`} y={y} denominator={denominator} />,
                ])}
              </tr>
            ))}
            <tr className="total">
              <th scope="row">All programs</th>
              <td className="num">{c.source_files}</td>
              <td className="num">{c.ts_functions}</td>
              {levels.map((y) => [
                <td key={`${y.level}t`} className="barcell group">
                  <TierBar counts={{ ...y.tiers, none: 0 }} total={Math.max(y.eligible, y.tiers.GOLD + y.tiers.SILVER + y.tiers.BRONZE)} />
                </td>,
                <YieldCell key={`${y.level}y`} y={y} denominator={denominator} />,
              ])}
            </tr>
          </tbody>
        </table>
        </div>
        <p className="note">
          Tier bars show GOLD, SILVER and BRONZE rows against the rows eligible at that level. Source functions are the
          Tree-sitter functions found in the preprocessed translation units, header functions once per unit.
        </p>
      </section>

      <section className="panel">
        <div className="panel-head">
          <h2>Tier transitions across levels</h2>
          <span className="sub">
            stored tiers · {trajectories.functions.length} functions followed by stable key · tiered at{' '}
            {LEVELS.map((level) => `-${level} ${trajectories.tiered[level]}`).join(', ')}
          </span>
        </div>
        <TierTransitions data={trajectories} route={route} />
      </section>

      <div className="grid-side">
        <section className="panel">
          <div className="panel-head">
            <h2>Candidate ambiguity</h2>
            <span className="sub">stage 3 · {ambiguity.at(-1)!.pairs} alignment pairs</span>
          </div>
          <AmbiguityChart levels={ambiguity} />
        </section>

        <section className="panel">
          <div className="panel-head">
            <h2>Decompiler output on GOLD functions</h2>
            <span className="sub">stored tiers · GOLD rows at {LEVELS.map((level) => `-${level} ${placeholder[level].n}`).join(', ')}</span>
          </div>
          <div className="grid-pair">
            <EcdfChart
              ecdfs={placeholder}
              domain={[0, 1]}
              ticks={[0, 0.25, 0.5, 0.75, 1]}
              xLabel="placeholder_type_rate"
              unit="GOLD rows"
              caption="ECDF of the placeholder type rate of GOLD rows per level"
            />
            <EcdfChart
              ecdfs={insnRatio}
              domain={[0, insnEnd]}
              ticks={Array.from({ length: insnEnd + 1 }, (_, i) => i)}
              xLabel="insn_to_c_ratio (instructions per decompiled C line)"
              unit="GOLD rows"
              caption="ECDF of the instruction-to-C ratio of GOLD rows per level"
            />
          </div>
          <p className="note">
            Each line is the share of a level's GOLD rows at or below the value on the x axis. Placeholder type rate: the
            share of a function's Ghidra variables whose type is a placeholder (a function without variables counts as
            0). Instruction-to-C ratio: assembly instructions per line of decompiled C. The four levels hold different
            functions (fewer rows are GOLD at higher levels), so the lines compare populations, not the same functions.
          </p>
        </section>
      </div>
    </div>
  );
}
