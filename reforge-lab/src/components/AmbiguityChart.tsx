import type { AmbiguityLevel } from '../core/charts.ts';

type Part = 'unique' | 'header' | 'other' | 'none';

const PARTS: readonly { id: Part; label: string }[] = [
  { id: 'unique', label: 'one candidate' },
  { id: 'header', label: 'several, header replication' },
  { id: 'other', label: 'several, other' },
  { id: 'none', label: 'no candidate' },
];

const share = (n: number, of: number) => (of === 0 ? '–' : `${((n / of) * 100).toFixed(1)} %`);

function Swatch({ part }: { part: Part }) {
  return (
    <svg className="swatch" width="12" height="10" aria-hidden="true">
      <rect className={`amb-${part}`} x="0" y="0" width="12" height="10" />
    </svg>
  );
}

/** 100 % stacked bar; segments in the fixed order of PARTS, a white rule between them. */
function StackedBar({ level, parts }: { level: AmbiguityLevel; parts: readonly Part[] }) {
  if (level.pairs === 0) return <svg className="hbar" aria-hidden="true" />;
  let start = 0;
  const segments = parts.map((part) => {
    const width = (level[part] / level.pairs) * 100;
    const segment = { part, start, width };
    start += width;
    return segment;
  });
  return (
    <svg className="hbar stacked" aria-hidden="true">
      {segments.map((s) => (s.width > 0 ? <rect key={s.part} className={`amb-${s.part}`} x={`${s.start}%`} y="0" width={`${s.width}%`} height="12" /> : null))}
      {segments.slice(1).map((s) => (s.width > 0 && s.start > 0 ? <line key={s.part} className="rule" x1={`${s.start}%`} x2={`${s.start}%`} y1="0" y2="12" /> : null))}
    </svg>
  );
}

/**
 * Candidate ambiguity by level: the share of alignment pairs with one source
 * candidate, with several because a header function was replicated, and with
 * several for other reasons. A table whose bars are the chart.
 */
export function AmbiguityChart({ levels }: { levels: readonly AmbiguityLevel[] }) {
  // "No candidate" is a column only when a dataset has such pairs.
  const parts = PARTS.filter((p) => p.id !== 'none' || levels.some((l) => l.none > 0));
  return (
    <figure className="chart ambiguity">
      {/* One hatch pattern for every bar of this chart. */}
      <svg className="defs" width="0" height="0" aria-hidden="true" focusable="false">
        <defs>
          <pattern id="amb-hatch" width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <rect className="amb-hatch-bg" width="5" height="5" />
            <line className="amb-hatch-line" x1="0" x2="0" y1="0" y2="5" />
          </pattern>
        </defs>
      </svg>
      <div className="scroll-x">
        <table className="data ambiguity-table">
          <thead>
            <tr>
              <th rowSpan={2}>Level</th>
              <th rowSpan={2} className="num">pairs</th>
              <th rowSpan={2}><span className="sr-only">bar</span></th>
              {parts.map((p) => (
                <th key={p.id} colSpan={2} className="group">
                  <Swatch part={p.id} />
                  {p.label}
                </th>
              ))}
            </tr>
            <tr>
              {parts.map((p) => [
                <th key={`${p.id}n`} className="num group">pairs</th>,
                <th key={`${p.id}s`} className="num">share</th>,
              ])}
            </tr>
          </thead>
          <tbody>
            {levels.map((level) => (
              <tr key={level.level} className={level.level === 'all' ? 'total' : ''}>
                <th scope="row">{level.level === 'all' ? 'All levels' : `-${level.level}`}</th>
                <td className="num">{level.pairs}</td>
                <td className="bar wide"><StackedBar level={level} parts={parts.map((p) => p.id)} /></td>
                {parts.map((p) => [
                  <td key={`${p.id}n`} className={level[p.id] === 0 ? 'num group zero' : 'num group'}>{level[p.id]}</td>,
                  <td key={`${p.id}s`} className={p.id === 'unique' ? 'num strong' : 'num'}>{share(level[p.id], level.pairs)}</td>,
                ])}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <figcaption className="note">
        Candidate ambiguity: alignment pairs by the number of source candidates stage 3 found for them. <b>Header
        replication</b>: two or more candidates and the stage-3 reason <code>HEADER_REPLICATION_COLLISION</code> — the
        same function text, included into several translation units. <b>Other</b>: two or more candidates without that
        reason. Bars show shares of the level's pairs.
      </figcaption>
    </figure>
  );
}
