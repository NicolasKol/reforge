import { useState } from 'react';
import type { PointerEvent, ReactNode } from 'react';

/** One step line: `shares[i]` of the series' `n` values are ≤ `xs[i]`; `xs` ascending. */
export interface StepSeries {
  id: string;
  label: string;
  /** Sets the line's colour and dash pattern (`--lvl`, `--dash`); see styles.css. */
  className: string;
  n: number;
  xs: readonly number[];
  shares: readonly number[];
  /** Drawn after the others, so on top of them. */
  front?: boolean;
}

export interface StepMarker {
  x: number;
  label: string;
  /** `current` also marks, on every line, the share strictly below x. */
  kind: 'current' | 'baseline';
}

interface Props {
  series: readonly StepSeries[];
  /** x range drawn; the caller passes one that holds every value. */
  domain: readonly [number, number];
  ticks: readonly number[];
  xLabel: string;
  caption: string;
  markers?: readonly StepMarker[];
  /** What one value is called in the hint ("pairs", "GOLD rows"). */
  unit: string;
  /** Lower end of the share axis, 0 unless the caller says otherwise (and says so in the caption). */
  yMin?: number;
  /** Replaces the default legend (one entry per series with its n). */
  legend?: ReactNode;
}

const W = 440;
const H = 280;
const PAD = { left: 40, right: 14, top: 16, bottom: 36 };
const PLOT_W = W - PAD.left - PAD.right;
const PLOT_H = H - PAD.top - PAD.bottom;

const fmt = (n: number) => Number(n.toFixed(2));

function formatX(x: number): string {
  return Number.isInteger(x) ? String(x) : x.toFixed(3).replace(/0+$/, '');
}

/** The step in force at x: the last one at or before it (`strict`: before it). Reads the series; computes nothing. */
function shareAt(s: StepSeries, x: number, strict: boolean): number {
  let share = 0;
  for (let i = 0; i < s.xs.length && (strict ? s.xs[i]! < x : s.xs[i]! <= x); i++) share = s.shares[i]!;
  return share;
}

/** Legend swatch of a line: colour and dash pattern. */
export function LineSwatch({ className }: { className: string }) {
  return (
    <svg className={`swatch ${className}`} width="26" height="8" aria-hidden="true">
      <line className="level-line" x1="0" x2="26" y1="4" y2="4" />
    </svg>
  );
}

/**
 * Empirical distribution functions as step lines. Hand-drawn SVG. Lines
 * differ in colour and in dash pattern; the legend carries both. The pointer
 * reads every line at one x.
 */
export function StepChart({ series, domain, ticks, xLabel, caption, markers = [], unit, yMin = 0, legend }: Props) {
  const [probe, setProbe] = useState<number | null>(null);
  const x = (v: number) => PAD.left + ((v - domain[0]) / (domain[1] - domain[0])) * PLOT_W;
  const y = (share: number) => PAD.top + (1 - (Math.max(share, yMin) - yMin) / (1 - yMin)) * PLOT_H;
  // Quarters from 0; from a raised floor, every 10 points.
  const yTicks =
    yMin === 0
      ? [0, 0.25, 0.5, 0.75, 1]
      : Array.from({ length: Math.round((1 - yMin) * 10) + 1 }, (_, i) => Number((yMin + i * 0.1).toFixed(1)));
  const mid = (domain[0] + domain[1]) / 2;

  const onMove = (e: PointerEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = ((e.clientX - box.left) / box.width) * W;
    const v = domain[0] + ((px - PAD.left) / PLOT_W) * (domain[1] - domain[0]);
    setProbe(v < domain[0] || v > domain[1] ? null : Number(v.toFixed(3)));
  };

  /** 0 (the axis floor) before the first value, then up to the share at each distinct value. */
  const path = (s: StepSeries): string => {
    let d = `M${fmt(x(domain[0]))},${fmt(y(yMin))}`;
    s.xs.forEach((v, i) => {
      d += `H${fmt(x(v))}V${fmt(y(s.shares[i]!))}`;
    });
    return `${d}H${fmt(x(domain[1]))}`;
  };

  return (
    <figure className="chart tall ecdf">
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={caption} onPointerMove={onMove} onPointerLeave={() => setProbe(null)}>
        {yTicks.map((tick) => (
          <g key={tick}>
            <line className="grid" x1={PAD.left} x2={W - PAD.right} y1={y(tick)} y2={y(tick)} />
            <text className="axis" x={PAD.left - 6} y={y(tick) + 3.5} textAnchor="end">
              {Number((tick * 100).toFixed(1))}
            </text>
          </g>
        ))}
        <text className="axis" x={PAD.left - 6} y={PAD.top - 6} textAnchor="end">
          %
        </text>
        {ticks.map((tick) => (
          <g key={tick}>
            <line className="grid" x1={x(tick)} x2={x(tick)} y1={PAD.top} y2={H - PAD.bottom} />
            <text className="axis" x={x(tick)} y={H - PAD.bottom + 13} textAnchor="middle">
              {tick}
            </text>
          </g>
        ))}
        <text className="axis" x={PAD.left + PLOT_W / 2} y={H - 6} textAnchor="middle">
          {xLabel}
        </text>

        {markers.map((m) => (
          <g key={m.kind} className={`threshold ${m.kind}`}>
            <line x1={x(m.x)} x2={x(m.x)} y1={PAD.top - 4} y2={H - PAD.bottom} />
            <text className="axis" x={x(m.x) + (m.x > mid ? -4 : 4)} y={m.kind === 'current' ? PAD.top + 6 : PAD.top + 18} textAnchor={m.x > mid ? 'end' : 'start'}>
              {m.label}
            </text>
          </g>
        ))}

        {[...series.filter((s) => !s.front), ...series.filter((s) => s.front)].map((s) =>
          s.n === 0 ? null : (
            <g key={s.id} className={s.className}>
              <path className="level-line" d={path(s)} />
              {markers
                .filter((m) => m.kind === 'current')
                .map((m) => (
                  <circle key={m.kind} className="level-dot" cx={x(m.x)} cy={y(shareAt(s, m.x, true))} r={3} />
                ))}
            </g>
          ),
        )}
        {probe !== null && <line className="probe" x1={x(probe)} x2={x(probe)} y1={PAD.top} y2={H - PAD.bottom} />}
      </svg>
      <figcaption>
        <span className="legend">
          {legend ??
            series.map((s) => (
              <span key={s.id} className="legend-item">
                <LineSwatch className={s.className} />
                {s.label} <span className="muted">n = {s.n}</span>
              </span>
            ))}
        </span>
        <span className="readout-line">
          {probe === null ? (
            <span className="muted">
              {caption}. Pointer over the plot reads the share of {unit} at or below a value.
            </span>
          ) : (
            <>
              ≤ {formatX(probe)}:{' '}
              {series.map((s) => (
                <span key={s.id} className="readout-item">
                  {s.label} {s.n === 0 ? '–' : `${(shareAt(s, probe, false) * 100).toFixed(1)} %`}
                </span>
              ))}
            </>
          )}
        </span>
      </figcaption>
    </figure>
  );
}
