import { useMemo, useState } from 'react';
import { LEVELS } from '../core/bundle.ts';
import type { JoinedRow } from '../core/bundle.ts';
import { VERDICTS } from '../core/charts.ts';
import type { AlignScatter, ScatterMark, Verdict } from '../core/charts.ts';
import { hrefFor } from '../state/data.ts';
import type { Route } from '../state/route.ts';
import { formatRatio } from './GateStrip.tsx';
import { LEVEL_SHAPE, LevelPoint, levelShapePath } from './levels.tsx';

interface Props {
  scatter: AlignScatter;
  rows: readonly JoinedRow[];
  route: Route;
  /** Stage-3 MATCH threshold in use, and the dataset's own. */
  threshold: number;
  baselineThreshold: number;
}

const W = 620;
const H = 330;
const PAD = { left: 44, right: 16, top: 28, bottom: 38 };
const PLOT_W = W - PAD.left - PAD.right;
const PLOT_H = H - PAD.top - PAD.bottom;
const R = 4;
/** Horizontal distance between marks that share one (gap, ratio). */
const DODGE = 9;
const GAP_TICKS = [0, 1, 3, 10, 30, 100, 300, 1000, 3000];

const VERDICT_LABEL: Record<Verdict, string> = { MATCH: 'MATCH', AMBIGUOUS: 'AMBIGUOUS', NO_MATCH: 'NO_MATCH' };

function nameOf(row: JoinedRow): string {
  return row.dwarf_function_name ?? `no name · ${row.dwarf_function_id}`;
}

function describe(mark: ScatterMark, row: JoinedRow): string {
  const was = mark.verdict === mark.baselineVerdict ? '' : ` (published parameters: ${mark.baselineVerdict})`;
  return `${row.test_case} · ${nameOf(row)} · -${mark.level} · gap ${mark.gap} · overlap ratio ${formatRatio(mark.ratio)} · ${mark.verdict}${was}`;
}

function VerdictSwatch({ verdict }: { verdict: Verdict }) {
  return (
    <svg className={`swatch v-${verdict}`} width="12" height="12" aria-hidden="true">
      <circle className="shape" cx="6" cy="6" r="4" />
      {verdict === 'AMBIGUOUS' && <circle className="core" cx="6" cy="6" r="1.5" />}
    </svg>
  );
}

/**
 * Stage-3 decision space: one mark per alignment pair, gap count against the
 * overlap ratio of the best candidate. Shape says the level; fill and colour
 * say the verdict under the current settings. The pairs at gap 0 and ratio
 * 1.0 are counted, not drawn. Every mark is a link into the Function view.
 */
export function AlignmentScatter({ scatter, rows, route, threshold, baselineThreshold }: Props) {
  const [active, setActive] = useState<number | null>(null);
  const maxGap = useMemo(() => Math.max(1, ...scatter.marks.map((m) => m.gap)), [scatter.marks]);
  // Tab order: level, then gap, then ratio.
  const marks = useMemo(
    () => [...scatter.marks].sort((a, b) => LEVELS.indexOf(a.level) - LEVELS.indexOf(b.level) || a.gap - b.gap || a.ratio - b.ratio || a.slot - b.slot),
    [scatter.marks],
  );

  const x = (gap: number) => PAD.left + (Math.log1p(gap) / Math.log1p(maxGap)) * PLOT_W;
  const y = (ratio: number) => PAD.top + (1 - ratio) * PLOT_H;
  const moved = threshold !== baselineThreshold;
  // Labels sit above their line; when the two lines are close, the lower line's label goes below it.
  const close = moved && Math.abs(y(threshold) - y(baselineThreshold)) < 14;
  const baselineLabelBelow = close && baselineThreshold < threshold;
  const currentLabelBelow = close && threshold < baselineThreshold;
  const activeMark = active === null ? null : (scatter.marks.find((m) => m.index === active) ?? null);
  const perfectParts = VERDICTS.filter((v) => scatter.perfect[v].all > 0).map((v) => `${scatter.perfect[v].all} ${VERDICT_LABEL[v]}`);
  const caption = 'Alignment decision space: gap count against overlap ratio, one mark per alignment pair';

  return (
    <figure className="chart tall scatter">
      <svg viewBox={`0 0 ${W} ${H}`} role="group" aria-label={caption}>
        {[0, 0.25, 0.5, 0.75, 1].map((tick) => (
          <g key={tick}>
            <line className="grid" x1={PAD.left} x2={W - PAD.right} y1={y(tick)} y2={y(tick)} />
            <text className="axis" x={PAD.left - 8} y={y(tick) + 3.5} textAnchor="end">
              {tick}
            </text>
          </g>
        ))}
        {GAP_TICKS.filter((tick) => tick <= maxGap).map((tick) => (
          <g key={tick}>
            <line className="grid" x1={x(tick)} x2={x(tick)} y1={PAD.top} y2={H - PAD.bottom} />
            <text className="axis" x={x(tick)} y={H - PAD.bottom + 13} textAnchor="middle">
              {tick}
            </text>
          </g>
        ))}
        <text className="axis" x={PAD.left + PLOT_W / 2} y={H - 6} textAnchor="middle">
          gap count (log scale of gap + 1)
        </text>
        <text className="axis" x={PAD.left - 8} y={PAD.top - 14} textAnchor="end">
          ratio
        </text>

        {moved && (
          <g className="threshold baseline">
            <line x1={PAD.left} x2={W - PAD.right} y1={y(baselineThreshold)} y2={y(baselineThreshold)} />
            <text className="axis" x={W - PAD.right - 2} y={y(baselineThreshold) + (baselineLabelBelow ? 12 : -4)} textAnchor="end">
              published {baselineThreshold}
            </text>
          </g>
        )}
        <g className="threshold current">
          <line x1={PAD.left} x2={W - PAD.right} y1={y(threshold)} y2={y(threshold)} />
          <text className="axis" x={W - PAD.right - 2} y={y(threshold) + (currentLabelBelow ? 12 : -4)} textAnchor="end">
            MATCH needs ratio ≥ {threshold}
          </text>
        </g>

        {/* The pile at gap 0, ratio 1.0: a count, not marks on top of each other. */}
        <g className="pile">
          <rect x={x(0) - 6} y={y(1) - 6} width={12} height={12} />
          <text className="axis" x={x(0) + 11} y={y(1) - 9}>
            {scatter.perfectTotal} pairs at gap 0, ratio 1.0
          </text>
        </g>

        {marks.map((m) => {
          const row = rows[m.index]!;
          const cx = x(m.gap) + (m.slot - (m.slots - 1) / 2) * DODGE;
          const cy = y(m.ratio);
          const label = describe(m, row);
          return (
            <a
              key={m.index}
              href={hrefFor({ ...route, view: 'function', program: row.test_case, fn: row.stable_key ?? `row:${row.key}` })}
              className={`mark v-${m.verdict}${m.index === active ? ' active' : ''}`}
              aria-label={label}
              onPointerEnter={() => setActive(m.index)}
              onPointerLeave={() => setActive((cur) => (cur === m.index ? null : cur))}
              onFocus={() => setActive(m.index)}
              onBlur={() => setActive((cur) => (cur === m.index ? null : cur))}
            >
              <title>{label}</title>
              <circle className="hit" cx={cx} cy={cy} r={R + 4} />
              {m.verdict !== m.baselineVerdict && <circle className="changed" cx={cx} cy={cy} r={R + 3} />}
              <path className="shape" d={levelShapePath(m.level, cx, cy, R)} />
              {m.verdict === 'AMBIGUOUS' && <circle className="core" cx={cx} cy={cy} r={1.4} />}
            </a>
          );
        })}
      </svg>
      <figcaption>
        <span className="legend">
          {LEVELS.map((level) => (
            <span key={level} className="legend-item">
              <LevelPoint level={level} />-{level} <span className="muted">{LEVEL_SHAPE[level]}</span>
            </span>
          ))}
          {VERDICTS.map((verdict) => (
            <span key={verdict} className="legend-item">
              <VerdictSwatch verdict={verdict} />
              {VERDICT_LABEL[verdict]}
            </span>
          ))}
          {scatter.changed > 0 && (
            <span className="legend-item">
              <svg className="swatch" width="14" height="14" aria-hidden="true">
                <circle className="changed" cx="7" cy="7" r="5.5" />
              </svg>
              verdict differs from published
            </span>
          )}
        </span>
        <span className="readout-line" aria-hidden={activeMark === null ? undefined : true}>
          {activeMark === null ? (
            <span className="muted">
              {scatter.marks.length} marks; the other {scatter.perfectTotal} pairs sit at gap 0, ratio 1.0 ({perfectParts.join(', ')}). Marks at one
              position are set side by side. A mark opens its function.
            </span>
          ) : (
            describe(activeMark, rows[activeMark.index]!)
          )}
        </span>
      </figcaption>
    </figure>
  );
}
