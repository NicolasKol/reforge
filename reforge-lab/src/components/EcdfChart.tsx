import { LEVELS } from '../core/bundle.ts';
import type { EcdfByLevel } from '../core/charts.ts';
import { levelClass } from './levels.tsx';
import { StepChart } from './StepChart.tsx';
import type { StepMarker } from './StepChart.tsx';

export type EcdfMarker = StepMarker;

interface Props {
  ecdfs: EcdfByLevel;
  /** x range drawn; values outside it would be clipped, so the caller passes one that holds them all. */
  domain: readonly [number, number];
  ticks: readonly number[];
  xLabel: string;
  caption: string;
  markers?: readonly EcdfMarker[];
  /** What one item is called in the hint ("pairs", "GOLD rows"). */
  unit: string;
}

/**
 * Empirical distribution functions, one step line per optimization level
 * (colour and dash pattern), from the counted distributions of charts.ts.
 */
export function EcdfChart({ ecdfs, ...rest }: Props) {
  const series = LEVELS.map((level) => {
    const e = ecdfs[level];
    return { id: level, label: `-${level}`, className: levelClass(level), n: e.n, xs: e.xs, shares: e.cum.map((c) => c / e.n) };
  });
  return <StepChart series={series} {...rest} />;
}
