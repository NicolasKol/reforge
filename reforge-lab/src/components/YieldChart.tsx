import { LEVELS } from '../core/bundle.ts';

export interface YieldSeries {
  id: string;
  label: string;
  /** One share (0–1) per level, null where undefined. */
  values: (number | null)[];
  /** CSS class that sets stroke and dash. */
  className: string;
  /** Print the value at each point: above it, below it, or not at all. */
  annotate?: 'above' | 'below';
}

const W = 520;
const H = 220;
const PAD = { left: 40, right: 18, top: 20, bottom: 26 };

function x(i: number): number {
  return PAD.left + (i * (W - PAD.left - PAD.right)) / (LEVELS.length - 1);
}

function y(share: number): number {
  return PAD.top + (1 - share) * (H - PAD.top - PAD.bottom);
}

/** Yield against optimization level, 0–100 %. Hand-drawn SVG, no chart library. */
export function YieldChart({ series, caption }: { series: YieldSeries[]; caption: string }) {
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  return (
    <figure className="chart">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={caption}>
        {ticks.map((t) => (
          <g key={t}>
            <line className="grid" x1={PAD.left} x2={W - PAD.right} y1={y(t)} y2={y(t)} />
            <text className="axis" x={PAD.left - 6} y={y(t) + 3.5} textAnchor="end">
              {t * 100}
            </text>
          </g>
        ))}
        {LEVELS.map((level, i) => (
          <text key={level} className="axis" x={x(i)} y={H - 8} textAnchor="middle">
            -{level}
          </text>
        ))}
        <text className="axis" x={PAD.left - 6} y={PAD.top - 9} textAnchor="end">
          %
        </text>
        {series.map((s) => {
          const points = s.values
            .map((v, i) => (v === null ? null : ([x(i), y(v)] as const)))
            .filter((p) => p !== null);
          return (
            <g key={s.id} className={s.className}>
              <polyline fill="none" points={points.map((p) => p.join(',')).join(' ')} />
              {s.values.map((v, i) =>
                v === null ? null : (
                  <g key={i}>
                    <circle cx={x(i)} cy={y(v)} r={3} />
                    {s.annotate && (
                      <text
                        className="point-label"
                        x={x(i)}
                        y={s.annotate === 'above' ? y(v) - 7 : y(v) + 15}
                        textAnchor={i === 0 ? 'start' : i === LEVELS.length - 1 ? 'end' : 'middle'}
                      >
                        {(v * 100).toFixed(1)}
                      </text>
                    )}
                  </g>
                ),
              )}
            </g>
          );
        })}
      </svg>
      <figcaption className="legend">
        {series.map((s) => (
          <span key={s.id} className={`legend-item ${s.className}`}>
            <svg width="26" height="8" aria-hidden="true">
              <line x1="0" x2="26" y1="4" y2="4" />
            </svg>
            {s.label}
          </span>
        ))}
      </figcaption>
    </figure>
  );
}
