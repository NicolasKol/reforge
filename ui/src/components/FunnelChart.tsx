import { LEVELS } from '../core/bundle.ts';
import type { Level } from '../core/bundle.ts';
import type { Funnel, FunnelStage } from '../core/charts.ts';
import { GATES } from '../core/gates.ts';
import { formatPercent } from '../core/stats.ts';

const COLUMNS: readonly (Level | 'all')[] = [...LEVELS, 'all'];

function columnLabel(column: Level | 'all'): string {
  return column === 'all' ? 'All levels' : `-${column}`;
}

/**
 * One funnel bar on a fixed 0…eligible scale: what is left (solid), what this
 * stage removed (the red piece after it), and a tick where the published
 * parameters leave the funnel. A switched-off gate draws an outline only.
 */
function Bar({ stage, column, of, baseline }: { stage: FunnelStage; column: Level | 'all'; of: number; baseline: number | null }) {
  if (of === 0) return <svg className="hbar" aria-hidden="true" />;
  const left = (stage.remaining[column] / of) * 100;
  const lost = stage.lost === null ? 0 : (stage.lost[column] / of) * 100;
  return (
    <svg className={stage.enabled ? 'hbar' : 'hbar off'} aria-hidden="true">
      <rect className="track" x="0" y="1" width="100%" height="10" />
      <rect className="left" x="0" y="1" width={`${left}%`} height="10" />
      {lost > 0 && <rect className="lost" x={`${left}%`} y="1" width={`${lost}%`} height="10" />}
      {baseline !== null && <line className="tick" x1={`${(baseline / of) * 100}%`} x2={`${(baseline / of) * 100}%`} y1="0" y2="12" />}
    </svg>
  );
}

function Lost({ stage, column }: { stage: FunnelStage; column: Level | 'all' }) {
  if (stage.id === 'ELIGIBLE') return <td className="num muted" />;
  if (stage.lost === null) {
    const n = stage.skipped?.[column] ?? 0;
    return (
      <td className="num off" title={`switched off: fails on ${n} row${n === 1 ? '' : 's'} still in, which stay in`}>
        off <span className="skipped">({n})</span>
      </td>
    );
  }
  const n = stage.lost[column];
  return <td className={n === 0 ? 'num zero' : 'num down'}>{n === 0 ? '0' : `−${n}`}</td>;
}

interface Props {
  funnel: Funnel;
  /** The funnel at the published parameters; drawn as ticks and a column when `modified`. */
  baseline: Funnel;
  modified: boolean;
}

/**
 * Confidence funnel: rows eligible for gold, then what is left after each
 * gate in ladder order, per level and over all levels. A table whose bars are
 * the chart; every bar's number stands next to it.
 */
export function FunnelChart({ funnel, baseline, modified }: Props) {
  const eligible = funnel.stages[0]!.remaining;
  const last = funnel.stages.at(-1)!;
  const baselineLast = baseline.stages.at(-1)!;
  const caption =
    'Confidence funnel: rows eligible for gold that are still in after each gate, in ladder order. ' +
    'Bars run from 0 to the eligible rows of their column; the red piece is what that gate removed' +
    (modified ? '; the tick marks where the published parameters stand.' : '.');

  return (
    <figure className="chart funnel">
      <div className="scroll-x">
        <table className="data funnel-table">
          <thead>
            <tr>
              <th rowSpan={2} colSpan={2}>Stage</th>
              {COLUMNS.map((column) => (
                <th key={column} colSpan={3} className="group">{columnLabel(column)}</th>
              ))}
              {modified && <th colSpan={2} className="group">Published, all levels</th>}
            </tr>
            <tr>
              {COLUMNS.map((column) => [
                <th key={`${column}b`} className="group"><span className="sr-only">bar</span></th>,
                <th key={`${column}r`} className="num">left</th>,
                <th key={`${column}l`} className="num">lost</th>,
              ])}
              {modified && [
                <th key="pl" className="num group">left</th>,
                <th key="pd" className="num">Δ</th>,
              ]}
            </tr>
          </thead>
          <tbody>
            {funnel.stages.map((stage, i) => {
              const gate = GATES.find((g) => g.id === stage.id);
              const base = baseline.stages[i]!;
              const delta = stage.remaining.all - base.remaining.all;
              return (
                <tr key={stage.id} className={stage.enabled ? '' : 'gate-off'}>
                  <td className="num gate-n">{gate?.n ?? ''}</td>
                  <th scope="row" className="name">
                    {gate ? gate.label : 'Eligible for gold'}
                    {!stage.enabled && <span className="tag off">off</span>}
                  </th>
                  {COLUMNS.map((column) => [
                    <td key={`${column}b`} className="bar group" title={modified ? `published parameters: ${base.remaining[column]} left` : undefined}>
                      <Bar stage={stage} column={column} of={eligible[column]} baseline={modified ? base.remaining[column] : null} />
                    </td>,
                    <td key={`${column}r`} className={column === 'all' ? 'num strong' : 'num'}>{stage.remaining[column]}</td>,
                    <Lost key={`${column}l`} stage={stage} column={column} />,
                  ])}
                  {modified && [
                    <td key="pl" className="num group">{base.remaining.all}</td>,
                    <td key="pd" className={delta === 0 ? 'num muted' : delta > 0 ? 'num up' : 'num down'}>
                      {delta === 0 ? '0' : `${delta > 0 ? '+' : '−'}${Math.abs(delta)}`}
                    </td>,
                  ]}
                </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <th scope="row" colSpan={2}>High confidence, of eligible</th>
              {COLUMNS.map((column) => (
                <td key={column} colSpan={3} className="num group">
                  {last.remaining[column]}/{eligible[column]} · {formatPercent(eligible[column] > 0 ? last.remaining[column] / eligible[column] : null)}
                </td>
              ))}
              {modified && (
                <td colSpan={2} className="num group">
                  {formatPercent(eligible.all > 0 ? baselineLast.remaining.all / eligible.all : null)}
                </td>
              )}
            </tr>
          </tfoot>
        </table>
      </div>
      <figcaption className="note">
        {caption} A row leaves at its first failing gate that is switched on — the gate the pipeline logs. A
        switched-off gate is skipped, so it reads <b>off</b>, not 0; the number in brackets is how many of the rows
        still in fail it and stay in.
        {funnel.gold.all !== last.remaining.all && (
          <>
            {' '}
            Of the {last.remaining.all} rows left, {funnel.gold.all} carry the tier GOLD: the name rule withholds a
            tier from the others.
          </>
        )}
      </figcaption>
    </figure>
  );
}
