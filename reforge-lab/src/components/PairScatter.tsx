import { useRef, useState } from 'react';
import type { KeyboardEvent } from 'react';
import { pairKind } from '../core/metrics.ts';
import type { PairCell, PairKind } from '../core/metrics.ts';
import type { PairedResult } from '../core/scores.ts';

interface Props {
  label: string;
  cells: readonly PairCell[];
  /** The file's paired result for this model and cohort; its counts stand under the plot. */
  result: PairedResult | null;
  /** |difference| at or below this is "unchanged", as in the file's counts. */
  zeroTolerance: number;
  /** Index into `cells` of the mark whose functions are listed, if it belongs to this panel. */
  selected: number | null;
  onSelect: (index: number | null) => void;
}

const W = 230;
const H = 242;
const PAD = { left: 30, right: 12, top: 24, bottom: 30 };
const PLOT = W - PAD.left - PAD.right;
/** Mark radius per square root of the count: area is proportional to the number of functions. */
const K = 2.1;
const LABEL_FROM = 5;

const KIND_WORDS: Record<PairKind, string> = {
  fail: 'F1 0 at both levels',
  same: 'unchanged',
  worse: 'worse at -O3',
  better: 'better at -O3',
};

const f = (v: number) => v.toFixed(3);

/**
 * One model's functions as F1 at -O0 against F1 at -O3. Scores are few and
 * discrete, so each distinct pair of values is one mark whose area is the
 * number of functions on it; counts of five and more are printed. Marks are
 * buttons: one tab stop per panel, arrow keys move between marks.
 */
export function PairScatter({ label, cells, result, zeroTolerance, selected, onSelect }: Props) {
  const [cursor, setCursor] = useState(0);
  const marks = useRef<(SVGGElement | null)[]>([]);
  const x = (v: number) => PAD.left + v * PLOT;
  const y = (v: number) => PAD.top + (1 - v) * PLOT;
  const tabStop = Math.min(cursor, Math.max(0, cells.length - 1));

  const onKey = (e: KeyboardEvent<SVGGElement>, index: number) => {
    let next: number | null = null;
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') next = Math.min(cells.length - 1, index + 1);
    else if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') next = Math.max(0, index - 1);
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = cells.length - 1;
    else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onSelect(selected === index ? null : index);
      return;
    }
    if (next === null) return;
    e.preventDefault();
    setCursor(next);
    marks.current[next]?.focus();
  };

  return (
    <figure className="chart tall pairs">
      <figcaption className="pairs-title">{label}</figcaption>
      <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label={`${label}: F1 at -O0 against F1 at -O3, one mark per distinct pair of values`}>
        {[0, 0.5, 1].map((tick) => (
          <g key={tick}>
            <line className="grid" x1={x(0)} x2={x(1)} y1={y(tick)} y2={y(tick)} />
            <line className="grid" x1={x(tick)} x2={x(tick)} y1={y(0)} y2={y(1)} />
            {tick > 0 && (
              <>
                <text className="axis" x={x(0) - 5} y={y(tick) + 3.5} textAnchor="end">{tick}</text>
                <text className="axis" x={x(tick)} y={y(0) + 13} textAnchor="middle">{tick}</text>
              </>
            )}
          </g>
        ))}
        <line className="diagonal" x1={x(0)} y1={y(0)} x2={x(1)} y2={y(1)} />
        <text className="axis" x={x(1)} y={H - 4} textAnchor="end">F1 at -O0 →</text>
        <text className="axis" x={x(0)} y={10}>↑ F1 at -O3</text>

        {cells.map((cell, i) => {
          const kind = pairKind(cell, zeroTolerance);
          const r = K * Math.sqrt(cell.count);
          const cx = x(cell.f1_o0);
          const cy = y(cell.f1_o3);
          const on = selected === i;
          const words = `${cell.count} function${cell.count === 1 ? '' : 's'}: F1 ${f(cell.f1_o0)} at -O0, ${f(cell.f1_o3)} at -O3 (${KIND_WORDS[kind]})`;
          return (
            <g
              key={i}
              ref={(el) => {
                marks.current[i] = el;
              }}
              className={`pair-mark k-${kind}${on ? ' on' : ''}`}
              role="button"
              tabIndex={i === tabStop ? 0 : -1}
              aria-pressed={on}
              aria-label={`${words}; list them`}
              onClick={() => {
                setCursor(i);
                onSelect(on ? null : i);
              }}
              onKeyDown={(e) => onKey(e, i)}
            >
              <title>{words}</title>
              <circle className="hit" cx={cx} cy={cy} r={Math.max(r + 2, 7)} />
              <circle className="shape" cx={cx} cy={cy} r={r} />
              {cell.count >= LABEL_FROM &&
                (kind === 'fail' ? (
                  <text className="count inside" x={cx} y={cy + 3.5} textAnchor="middle">{cell.count}</text>
                ) : (
                  <text className="count" x={cx - r - 2} y={cy - r + 1} textAnchor="end">{cell.count}</text>
                ))}
            </g>
          );
        })}
      </svg>
      <p className="pairs-counts">
        {result === null ? (
          'no paired result in the file'
        ) : (
          <>
            <span className="k-worse"><i className="key" />worse {result.n_degraded}</span>
            <span className="k-better"><i className="key" />better {result.n_improved}</span>
            <span className="k-same"><i className="key" />unchanged {result.n_unchanged}</span>
            <span className="k-fail"><i className="key" />of these, F1 0 at both {result.n_always_fail}</span>
            <span className="muted">n {result.n_pairs}</span>
          </>
        )}
      </p>
    </figure>
  );
}
